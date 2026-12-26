"""Trusted fixture registry and static function inventory.

This module is inventory-only: it never compiles, links, or executes source.
Execution stays confined to ``app.verification.executor``, which independently
validates every path against the same trusted ``benchmarks/fixtures`` root.

Fixture resolution is a strict allowlist: a fixture must be one of the static
:data:`ALLOWED_FIXTURES` names and a directory directly under
:data:`FIXTURE_ROOT` containing ``<name>.cpp`` and ``<name>.h``. Arbitrary
paths, repository ids and traversal segments are never accepted. Repository
inventory is read-only metadata and text extraction; uploaded code is never
run.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from app import repository_service
from app.config import REPOSITORY_IGNORE_DIRS

FIXTURE_ROOT = (Path(__file__).resolve().parents[2] / "benchmarks" / "fixtures").resolve()
_REPO_ROOT = Path(__file__).resolve().parents[2]

# Explicit static allowlist of the checked-in trusted fixtures. Discovery never
# scans arbitrary directories; every resolved fixture folder must be a direct
# child of FIXTURE_ROOT and match one of these names.
ALLOWED_FIXTURES: tuple[str, ...] = (
    "calculator",
    "date_utils",
    "encoding_utils",
    "string_utils",
)

MAX_INVENTORY_FILES = 200
MAX_INVENTORY_FUNCTIONS = 500
MAX_INVENTORY_FILE_BYTES = 1024 * 1024
MAX_INVENTORY_TOTAL_BYTES = 4 * 1024 * 1024
MAX_SCAN_CHARS = MAX_INVENTORY_FILE_BYTES

_CPP_EXTENSIONS = {".c", ".cc", ".cpp", ".cxx", ".h", ".hpp"}
_FIXTURE_NAME_PATTERN = re.compile(r"^[a-z0-9_]+$")


class FixtureNotFoundError(ValueError):
    """Raised when a fixture name is not a trusted checked-in fixture."""


class FunctionNotFoundError(ValueError):
    """Raised when a function is not defined by the requested fixture."""


class RepositoryNotFoundError(ValueError):
    """Raised when a repository id is invalid or unknown."""


# Mask comments and string/char literals while preserving offsets and newlines
# so brace matching and line numbers stay correct. Mirrors the screen used by
# the generation module; inventory only needs a masked copy for token scans.
_COMMENT_OR_LITERAL = re.compile(
    r'(?:u8|u|U|L)?R"(?P<raw_delim>[^ ()\\\t\r\n]{0,16})\(.*?\)(?P=raw_delim)"'
    r'|(?:u8|u|U|L)?"(?:\\.|[^"\\])*"'
    r"|(?:u|U|L)?'(?:\\.|[^'\\])*'"
    r"|//[^\n]*|/\*.*?\*/",
    re.DOTALL,
)


_PREPROCESSOR_LINE = re.compile(r"(?m)^[ \t]*#[^\n]*")


def _mask_non_code(source: str) -> str:
    """Blank comments, literals and preprocessor lines, preserving offsets/newlines."""

    def replace(match: re.Match[str]) -> str:
        return "".join("\n" if char == "\n" else " " for char in match.group(0))

    return _PREPROCESSOR_LINE.sub(replace, _COMMENT_OR_LITERAL.sub(replace, source))


# "<return type> name(params) [const|noexcept|override|final] {".
# The signature is recovered from the statement boundary so multiline
# signatures collapse cleanly and earlier statements are never absorbed.
_NAME_PAREN = re.compile(r"\b(?P<name>[A-Za-z_]\w*)\s*\(")
_QUALIFIERS = re.compile(
    r"\s*(?:const\b\s*)?(?:noexcept\b(?:\s*\([^()]*\))?\s*)?"
    r"(?:override\b\s*)?(?:final\b\s*)?\{"
)
_PREFIX_CHARS = re.compile(r"[A-Za-z0-9_:<>,\s\*&]*")

_KEYWORDS = frozenset(
    {
        "if", "for", "while", "switch", "catch", "return", "sizeof", "decltype",
        "alignof", "static_assert", "new", "delete", "throw", "else", "do",
        "case", "default", "try", "co_await", "co_return", "co_yield", "using",
        "namespace", "template", "operator", "constexpr", "consteval", "constinit",
        "typedef", "struct", "class", "enum", "union", "public", "private",
        "protected", "virtual", "friend", "explicit", "inline", "static",
        "const", "volatile", "requires",
    }
)

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

_NUMERIC_TYPE = re.compile(r"\b(?:int|long|double|float|short|size_t|unsigned)\b")
# The checked-in reference flags require ``numeric`` for interfaces with numeric
# types, for bodies declaring numeric locals (e.g. trim's std::size_t), and for
# bodies that manipulate numeric literals (e.g. starts_with compares against 0),
# so all three are considered.
_NUMERIC_LITERAL = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")
_LOOP_PATTERN = re.compile(r"\b(?:for|while)\s*\(")
_BRANCH_PATTERN = re.compile(r"\b(?:if|switch)\s*\(")
_THROW_PATTERN = re.compile(r"\bthrow\b")
_MANUAL_MEMORY_PATTERN = re.compile(r"\b(?:new|delete|malloc|calloc|realloc|free)\b")
_STRING_TOKENS = ("std::string", "string", "char*", "c_str", "substr", "compare(")


@dataclass(frozen=True)
class _Definition:
    name: str
    signature: str
    line: int
    source: str
    params: str
    body: str


def _collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _block_end(masked: str, opening: int) -> int:
    depth = 0
    for index in range(opening, len(masked)):
        char = masked[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
    return -1


def _match_paren(masked: str, opening: int) -> int:
    depth = 0
    for index in range(opening, len(masked)):
        char = masked[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
    return -1


def _plausible_signature(signature: str) -> bool:
    stripped = signature.strip()
    if not stripped:
        return False
    if stripped.endswith((",", "=", "+", "-", "/", "%", "!", "?", ";", "(", "[", "{")):
        return False
    last_token = stripped.split()[-1].rstrip(":")
    if not last_token or last_token in _KEYWORDS:
        return False
    if stripped in _KEYWORDS:
        return False
    return True


def _scan_definitions(source: str) -> list[_Definition]:
    """Return function definitions found in ``source`` in one linear scan.

    Finds ``name(``, matches its parentheses, requires a body brace, and
    recovers the signature from the previous statement boundary. Comments,
    literals and preprocessor lines are masked first so brace matching cannot
    be confused by braces in strings. Unbalanced braces are skipped, never
    looped on.
    """
    masked = _mask_non_code(source)
    definitions: list[_Definition] = []
    seen: set[str] = set()
    consumed_until = -1
    for match in _NAME_PAREN.finditer(masked):
        if match.start() < consumed_until:
            continue
        name = match.group("name")
        if name in _KEYWORDS or name in seen:
            continue
        paren_open = match.end() - 1
        paren_close = _match_paren(masked, paren_open)
        if paren_close < 0:
            continue
        qualifiers = _QUALIFIERS.match(masked, paren_close + 1)
        if qualifiers is None:
            continue
        opening = qualifiers.end() - 1
        prefix_start = max(
            masked.rfind(";", 0, match.start()),
            masked.rfind("{", 0, match.start()),
            masked.rfind("}", 0, match.start()),
        ) + 1
        prefix = masked[prefix_start:match.start()]
        if not prefix.strip() or not _PREFIX_CHARS.fullmatch(prefix):
            continue
        if not _plausible_signature(prefix):
            continue
        stripped_prefix = prefix.strip()
        # Reject constructors: "Foo::Foo(" or "Foo(" inside a class body.
        if stripped_prefix.endswith("::"):
            owner = stripped_prefix.rstrip(":").split("::")[-1].strip()
            if owner == name:
                continue
        closing = _block_end(masked, opening)
        if closing < 0:
            continue
        leading = len(prefix) - len(prefix.lstrip())
        start = prefix_start + leading
        definitions.append(
            _Definition(
                name=name,
                signature=_collapse(source[start:opening]),
                line=source.count("\n", 0, start) + 1,
                source=source[start:closing + 1],
                params=masked[paren_open + 1:paren_close],
                body=masked[opening + 1:closing],
            )
        )
        seen.add(name)
        consumed_until = closing + 1
    return definitions


def _risk_flags(definition: _Definition) -> list[str]:
    flags: set[str] = set()
    interface = definition.signature
    if (
        _NUMERIC_TYPE.search(interface)
        or _NUMERIC_TYPE.search(definition.body)
        or _NUMERIC_LITERAL.search(definition.body)
    ):
        flags.add("numeric")
    if "*" in definition.params or "[" in definition.params:
        flags.add("pointer_or_buffer")
    string_text = interface + "\n" + definition.body
    if any(token in string_text for token in _STRING_TOKENS):
        flags.add("string_handling")
    if _LOOP_PATTERN.search(definition.body):
        flags.add("loops")
    if _BRANCH_PATTERN.search(definition.body) or "?" in definition.body:
        flags.add("branches")
    if re.search(r"\b" + re.escape(definition.name) + r"\s*\(", definition.body):
        flags.add("recursion")
    if "/" in definition.body or "%" in definition.body:
        flags.add("division")
    if _THROW_PATTERN.search(definition.body):
        flags.add("exceptions")
    if _MANUAL_MEMORY_PATTERN.search(definition.body):
        flags.add("manual_memory")
    return sorted(flags)


def _inventory_entries(source: str, file_label: str) -> list[dict]:
    return [
        {
            "name": definition.name,
            "signature": definition.signature,
            "file": file_label,
            "line": definition.line,
            "risk_flags": _risk_flags(definition),
        }
        for definition in _scan_definitions(source)
    ]


def _display_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(_REPO_ROOT).as_posix()
    except (OSError, ValueError):
        return path.name


def _fixture_dir(name: str) -> Path | None:
    if not isinstance(name, str) or name not in ALLOWED_FIXTURES:
        return None
    if not _FIXTURE_NAME_PATTERN.fullmatch(name):
        return None
    try:
        folder = (FIXTURE_ROOT / name).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    # Direct child of the trusted root only: no nested directories, no symlink
    # escapes, and never a bare file such as benchmarks/fixtures/SEEDED_BUGS.md.
    if folder.parent != FIXTURE_ROOT or not folder.is_dir():
        return None
    if not folder.is_relative_to(FIXTURE_ROOT):
        return None
    source_path = folder / f"{name}.cpp"
    header_path = folder / f"{name}.h"
    if not source_path.is_file() or not header_path.is_file():
        return None
    try:
        if source_path.resolve().parent != folder or not source_path.resolve().is_relative_to(FIXTURE_ROOT):
            return None
        if header_path.resolve().parent != folder or not header_path.resolve().is_relative_to(FIXTURE_ROOT):
            return None
    except (OSError, RuntimeError):
        return None
    return folder


def get_fixture(name: str) -> dict | None:
    """Return trusted fixture contents and inventory, or ``None`` if not allowed."""
    folder = _fixture_dir(name)
    if folder is None:
        return None
    source_path = folder / f"{name}.cpp"
    header_path = folder / f"{name}.h"
    try:
        source = source_path.read_text(encoding="utf-8")
        header = header_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    functions = _inventory_entries(source[:MAX_SCAN_CHARS], _display_path(source_path))
    seen = {entry["name"] for entry in functions}
    functions.extend(
        entry
        for entry in _inventory_entries(header[:MAX_SCAN_CHARS], _display_path(header_path))
        if entry["name"] not in seen
    )
    return {
        "name": name,
        "functions": functions,
        "source_path": source_path,
        "header_path": header_path,
        "fixture_dir": folder,
        "source": source,
        "header": header,
    }


def list_fixtures() -> list[dict]:
    """Return ``[{"name", "functions"}]`` for every allowlisted fixture, sorted by name."""
    fixtures: list[dict] = []
    if not FIXTURE_ROOT.is_dir():
        return fixtures
    for name in sorted(ALLOWED_FIXTURES):
        data = get_fixture(name)
        if data is None:
            continue
        fixtures.append(
            {"name": data["name"], "functions": [entry["name"] for entry in data["functions"]]}
        )
    return fixtures


def inventory_fixture(name: str) -> dict:
    """Return the static function inventory for one trusted fixture."""
    data = get_fixture(name)
    if data is None:
        raise FixtureNotFoundError(f"Unknown fixture: {name}")
    return {"source": "fixture", "fixture": name, "functions": data["functions"]}


def resolve_function(fixture: str, function: str) -> dict:
    """Resolve a trusted fixture function into generation/execution context."""
    data = get_fixture(fixture)
    if data is None:
        raise FixtureNotFoundError(f"Unknown fixture: {fixture}")
    if not isinstance(function, str) or not _IDENTIFIER.fullmatch(function):
        raise FunctionNotFoundError(f"Unknown function {function!r} for fixture {fixture!r}")
    meta = next((entry for entry in data["functions"] if entry["name"] == function), None)
    if meta is None:
        raise FunctionNotFoundError(
            f"Unknown function {function!r} for fixture {fixture!r}"
        )
    definition = next(
        (
            candidate
            for candidate in _scan_definitions(data["source"][:MAX_SCAN_CHARS])
            + _scan_definitions(data["header"][:MAX_SCAN_CHARS])
            if candidate.name == function
        ),
        None,
    )
    if definition is None:
        raise FunctionNotFoundError(
            f"Function {function!r} has no definition in fixture {fixture!r}"
        )
    return {
        "fixture": fixture,
        "function": function,
        "source_path": data["source_path"],
        "header_path": data["header_path"],
        "fixture_dir": data["fixture_dir"],
        "source": data["source"],
        "header": data["header"],
        "function_source": definition.source,
        "signature": definition.signature,
        "meta": meta,
    }


def _iter_cpp_files(source_dir: Path):
    """Yield C/C++ files under ``source_dir`` in sorted order, skipping symlinks."""
    ignore = set(REPOSITORY_IGNORE_DIRS)
    for current_root, dir_names, file_names in os.walk(source_dir, followlinks=False):
        root_path = Path(current_root)
        dir_names[:] = sorted(
            name
            for name in dir_names
            if name not in ignore and not (root_path / name).is_symlink()
        )
        for file_name in sorted(file_names):
            candidate = root_path / file_name
            if candidate.suffix.lower() in _CPP_EXTENSIONS and not candidate.is_symlink():
                yield candidate


def inventory_repository(repository_id: str) -> dict:
    """Return a read-only C/C++ inventory for an uploaded repository.

    Uses the repository service for UUID/metadata guards and path-safe reads.
    Only C/C++ text files under ``workspace/repo_<uuid>/source`` are read;
    symlinks and undecodable files are skipped. Caps: 200 files, 500
    functions, 1 MiB per file, 4 MiB total (``truncated: true`` when hit).
    Never compiles, links, indexes, or executes uploaded code.
    """
    metadata = repository_service.get_repository(repository_id)
    if metadata is None:
        raise RepositoryNotFoundError(f"Repository not found: {repository_id}")
    try:
        source_dir = repository_service._source_dir(repository_id).resolve(strict=True)
        workspace_root = Path(repository_service.WORKSPACE_DIR).resolve()
    except (OSError, RuntimeError, ValueError):
        raise RepositoryNotFoundError(f"Repository not found: {repository_id}")
    expected_parent = workspace_root / f"repo_{repository_id}"
    if (
        source_dir != expected_parent / "source"
        or not source_dir.is_relative_to(workspace_root)
        or not source_dir.is_dir()
    ):
        raise RepositoryNotFoundError(f"Repository not found: {repository_id}")

    functions: list[dict] = []
    truncated = False
    stop = False
    files_seen = 0
    total_bytes = 0
    for path in _iter_cpp_files(source_dir):
        if files_seen >= MAX_INVENTORY_FILES:
            truncated = True
            break
        try:
            if path.is_symlink():
                continue
            resolved = path.resolve(strict=True)
            if not resolved.is_relative_to(source_dir) or resolved == source_dir:
                continue
            stat = resolved.stat()
            relative = resolved.relative_to(source_dir)
        except (OSError, RuntimeError, ValueError):
            continue
        if resolved.suffix.lower() not in _CPP_EXTENSIONS:
            continue
        files_seen += 1
        if stat.st_size > MAX_INVENTORY_FILE_BYTES:
            truncated = True
            continue
        if total_bytes + stat.st_size > MAX_INVENTORY_TOTAL_BYTES:
            truncated = True
            break
        relative_posix = relative.as_posix()
        content = repository_service.get_source_file_content(repository_id, relative_posix)
        if content is None:
            continue
        total_bytes += stat.st_size
        if len(content) > MAX_SCAN_CHARS:
            truncated = True
            content = content[:MAX_SCAN_CHARS]
        for entry in _inventory_entries(content, relative_posix):
            if len(functions) >= MAX_INVENTORY_FUNCTIONS:
                truncated = True
                stop = True
                break
            functions.append(entry)
        if stop:
            break
    return {
        "source": "repository",
        "repository_id": repository_id,
        "functions": functions,
        "truncated": truncated,
    }

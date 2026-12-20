import io
import json
import stat
import zipfile

import pytest

from app import repository_service


def _make_zip(entries, *, compression=zipfile.ZIP_STORED):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=compression) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return buffer.getvalue()


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(repository_service, "WORKSPACE_DIR", tmp_path)
    return tmp_path


@pytest.mark.parametrize(
    "member_name",
    [
        "../evil.txt",
        "a/../../evil.txt",
        "/tmp/evil.txt",
        "..\\..\\evil.txt",
        "C:\\evil.txt",
        "C:/evil.txt",
    ],
)
def test_upload_rejects_unsafe_member_paths(workspace, member_name):
    archive = _make_zip([(member_name, "data"), ("safe.txt", "ok")])
    with pytest.raises(ValueError, match="Unsafe path"):
        repository_service.upload_repository(archive, "unsafe.zip")
    assert list(workspace.iterdir()) == []


def test_upload_rejects_too_many_members(workspace, monkeypatch):
    monkeypatch.setattr(repository_service, "MAX_ZIP_MEMBERS", 2)
    archive = _make_zip([("a.txt", "a"), ("b.txt", "b"), ("c.txt", "c")])
    with pytest.raises(ValueError, match="too many files"):
        repository_service.upload_repository(archive, "many.zip")
    assert list(workspace.iterdir()) == []


def test_upload_rejects_declared_expanded_size_over_limit(workspace, monkeypatch):
    monkeypatch.setattr(repository_service, "MAX_EXTRACTED_SIZE", 10)
    archive = _make_zip([("payload.bin", b"x" * 32)])
    with pytest.raises(ValueError, match="expanded size"):
        repository_service.upload_repository(archive, "big.zip")
    assert list(workspace.iterdir()) == []


def test_upload_rejects_compression_ratio_bomb(workspace):
    archive = _make_zip(
        [("bomb.bin", b"\0" * (1024 * 1024))], compression=zipfile.ZIP_DEFLATED
    )
    assert len(archive) < (1024 * 1024) // repository_service.MAX_COMPRESSION_RATIO
    with pytest.raises(ValueError, match="compression ratio"):
        repository_service.upload_repository(archive, "bomb.zip")
    assert list(workspace.iterdir()) == []


def test_upload_rejects_symlink_member(workspace):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        link = zipfile.ZipInfo("link")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(link, "/etc/passwd")
        zf.writestr("ok.txt", "ok")
    with pytest.raises(ValueError, match="[Ss]ymbolic link"):
        repository_service.upload_repository(buffer.getvalue(), "link.zip")
    assert list(workspace.iterdir()) == []


def test_upload_extracts_normal_zip_and_writes_metadata(workspace):
    source_text = "int main(void) { return 0; }\n"
    readme_text = "# demo\n"
    archive = _make_zip([("src/main.c", source_text), ("README.md", readme_text)])
    metadata = repository_service.upload_repository(archive, "demo-project.zip")

    repo_dir = workspace / f"{repository_service.REPO_PREFIX}{metadata['repository_id']}"
    source_dir = repo_dir / "source"
    assert metadata["repository_name"] == "demo-project"
    assert metadata["status"] == repository_service.REPOSITORY_STATUS
    assert metadata["total_files"] == 2
    assert metadata["repository_size"] == len(source_text) + len(readme_text)
    assert (source_dir / "src/main.c").read_text(encoding="utf-8") == source_text
    assert (source_dir / "README.md").read_text(encoding="utf-8") == readme_text
    assert (repo_dir / "metadata.json").exists()


def test_upload_cleans_up_partial_directory_on_extraction_failure(workspace):
    archive = _make_zip([("blocked", "file"), ("blocked/nested.txt", "nested")])
    with pytest.raises(OSError):
        repository_service.upload_repository(archive, "conflict.zip")
    assert list(workspace.iterdir()) == []


def test_path_containment_rejects_prefix_sibling(workspace):
    archive = _make_zip([("main.c", "int main(void) { return 0; }\n")])
    metadata = repository_service.upload_repository(archive, "demo.zip")
    repo_id = metadata["repository_id"]
    repo_dir = workspace / f"{repository_service.REPO_PREFIX}{repo_id}"
    sibling = repo_dir / "source_evil"
    sibling.mkdir()
    (sibling / "secret.txt").write_text("secret", encoding="utf-8")

    assert (
        repository_service.get_source_file_content(
            repo_id, "../source_evil/secret.txt"
        )
        is None
    )

    repository_service._update_metadata(repo_id, {"status": "READY"})
    result = repository_service.retrieve_file_context(
        repo_id, "../source_evil/secret.txt"
    )
    assert result == {"found": False, "error": "Invalid file path"}


def test_upload_counts_directory_entries_toward_member_limit(workspace, monkeypatch):
    monkeypatch.setattr(repository_service, "MAX_ZIP_MEMBERS", 2)
    archive = _make_zip(
        [
            ("dir1/", ""),
            ("dir2/", ""),
            ("dir3/", ""),
            ("main.c", "int main(void) { return 0; }\n"),
        ]
    )
    with pytest.raises(ValueError, match="too many files"):
        repository_service.upload_repository(archive, "dirs.zip")
    assert list(workspace.iterdir()) == []


def test_upload_ignores_symlink_member_in_ignored_directory(workspace):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        link = zipfile.ZipInfo("node_modules/.bin/tool")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(link, "/etc/passwd")
        zf.writestr("main.c", "int main(void) { return 0; }\n")

    metadata = repository_service.upload_repository(
        buffer.getvalue(), "ignored-link.zip"
    )
    assert metadata["total_files"] == 1
    source_dir = (
        workspace
        / f"{repository_service.REPO_PREFIX}{metadata['repository_id']}"
        / "source"
    )
    assert sorted(
        p.relative_to(source_dir).as_posix() for p in source_dir.rglob("*")
    ) == ["main.c"]


def test_upload_ignores_backslash_separated_ignored_member(workspace):
    archive = _make_zip(
        [(".git\\config", "secret"), ("main.c", "int main(void) { return 0; }\n")]
    )
    metadata = repository_service.upload_repository(archive, "backslash.zip")
    assert metadata["total_files"] == 1
    source_dir = (
        workspace
        / f"{repository_service.REPO_PREFIX}{metadata['repository_id']}"
        / "source"
    )
    assert sorted(
        p.relative_to(source_dir).as_posix() for p in source_dir.rglob("*")
    ) == ["main.c"]


def test_upload_rejects_empty_zip(workspace):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w"):
        pass
    with pytest.raises(ValueError, match="Empty repository: ZIP file contains no files"):
        repository_service.upload_repository(buffer.getvalue(), "empty.zip")
    assert list(workspace.iterdir()) == []


def test_upload_rejects_zip_with_only_ignored_members(workspace):
    archive = _make_zip([("node_modules/x.txt", "x"), (".git/config", "cfg")])
    with pytest.raises(
        ValueError, match="no files found after filtering ignored directories"
    ):
        repository_service.upload_repository(archive, "ignored.zip")
    assert list(workspace.iterdir()) == []


def test_upload_rejects_garbage_and_truncated_archives(workspace):
    valid = _make_zip([("main.c", "int main(void) { return 0; }\n")])
    for payload in (b"not a zip file", valid[: len(valid) // 2]):
        with pytest.raises(ValueError, match="Invalid or corrupted ZIP file"):
            repository_service.upload_repository(payload, "bad.zip")
        assert list(workspace.iterdir()) == []


def test_upload_rejects_crc_corrupted_member(workspace):
    payload_text = b"int main(void) { return 0; }\n" * 4
    archive = bytearray(_make_zip([("main.c", payload_text)]))
    payload_index = archive.index(payload_text)
    archive[payload_index] ^= 0xFF

    with pytest.raises(ValueError) as exc_info:
        repository_service.upload_repository(bytes(archive), "corrupt-crc.zip")
    assert str(exc_info.value).startswith("Corrupted ZIP file")
    assert list(workspace.iterdir()) == []


def test_delete_repository_rejects_traversal_id(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setattr(repository_service, "WORKSPACE_DIR", workspace)
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "keep.txt").write_text("keep", encoding="utf-8")

    assert repository_service.delete_repository("../../../victim") is False
    assert victim.is_dir()
    assert (victim / "keep.txt").read_text(encoding="utf-8") == "keep"


def test_get_repository_rejects_traversal_suffixed_uuid(workspace):
    archive = _make_zip([("main.c", "int main(void) { return 0; }\n")])
    metadata = repository_service.upload_repository(archive, "demo.zip")
    repo_id = metadata["repository_id"]
    assert repository_service.get_repository(repo_id) is not None
    assert repository_service.get_repository(f"{repo_id}\\..\\..\\..") is None
    assert repository_service.get_repository(f"{repo_id}/../../..") is None


def test_invalid_repository_ids_behave_as_not_found(workspace):
    invalid_ids = (
        "../../../evil",
        "not-a-uuid",
        "",
        "12345678-1234-1234-1234-123456789abc/../../x",
    )
    for repo_id in invalid_ids:
        assert repository_service.get_repository(repo_id) is None
        assert repository_service.delete_repository(repo_id) is False
        assert repository_service.get_source_file_content(repo_id, "main.c") is None
        assert repository_service.get_repository_tree(repo_id) is None
        assert repository_service.analyze_repository(repo_id) is None
        assert repository_service.index_repository(repo_id) is None
        assert repository_service.retrieve_file_context(repo_id, "main.c") == {
            "found": False,
            "error": "Repository not found",
        }
        assert repository_service._load_metadata(repo_id) is None
        assert repository_service._update_metadata(repo_id, {"status": "READY"}) is None
        with pytest.raises(ValueError):
            repository_service._repo_dir(repo_id)


def test_list_repositories_skips_non_uuid_directory_names(workspace):
    archive = _make_zip([("main.c", "int main(void) { return 0; }\n")])
    metadata = repository_service.upload_repository(archive, "valid.zip")
    rogue = workspace / f"{repository_service.REPO_PREFIX}not-a-uuid"
    rogue.mkdir()
    (rogue / "metadata.json").write_text(
        json.dumps({"repository_id": "not-a-uuid", "repository_name": "rogue"}),
        encoding="utf-8",
    )
    assert repository_service.list_repositories() == [metadata]

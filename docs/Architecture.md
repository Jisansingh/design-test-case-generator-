# AI Testing Studio Architecture

This document describes the current repository as of the v2 verification work. The backend app title is `AI Test Generator API`; the React console is branded `AI Testing Studio`. The source code is authoritative; see `README.md` for setup, benchmark numbers, and limitations.

## 1. Scope and execution boundary

The system has two execution modes with deliberately different trust levels:

- **Verified fixture pipeline (current path):** generates C++17 tests with Groq and genuinely compiles/runs them against four allowlisted fixtures under `benchmarks/fixtures/`. It measures coverage, runs ASan/UBSan, optionally runs `cppcheck`, and supports deterministic mutation testing.
- **Legacy simulation:** keyword-based test simulation and reports from the earlier single-file/repository workflow. It remains only under `/legacy/...` routes with explicit simulated headers/fields; the unversioned endpoints return HTTP `410`. It is never presented as verified execution.

Hard boundaries:

1. **Only trusted checked-in fixtures can execute.** The allowlist is `calculator`, `date_utils`, `encoding_utils`, and `string_utils`. Uploaded repositories, imported/pasted code, and arbitrary paths are inventory/analysis only.
2. **There is no sandbox and no authentication.** Trusted fixture code and generated C++ test bodies execute natively on the host as the current user. Do not expose this service publicly or accept untrusted execution requests until container isolation and auth exist.
3. **Generated-code screening is a safeguard, not a security boundary.** A token-based screen rejects a narrow list of dangerous constructs and vacuous tests before compilation, but the real boundary is the fixture allowlist plus path containment.

## 2. Component map

```text
React Console (frontend/)
  |  /api proxy (Vite dev server) or same-origin proxy
  v
FastAPI app (app/main.py)
  |-- Legacy/project/repository/crash routes
  |     |-- WorkspaceManager (workspace/, metadata, reports)
  |     |-- llm_service.py (Groq code/test generation)
  |     |-- execution_service.py (keyword simulation; legacy only)
  |     |-- repository_service.py + indexing_service.py (ZIP inventory/analysis/CBM)
  |     |-- crash_service.py + crash_ai_service.py (sample crash via g++/lldb + LLM)
  |
  |-- /verification router (app/verification/routes.py)
        |-- fixtures.py       allowlisted fixture/function registry + read-only inventory
        |-- job_store.py      SQLite verification_jobs + mutation_jobs
        |-- runner.py         serialized verification stage orchestration + reports
        |-- generation.py     strict JSON generation, repair, safety/vacuity screen
        |-- executor.py       trusted-path g++ compile/run with bounded timeouts
        |-- coverage.py       gcov / llvm-cov gcov parsing
        |-- sanitizers.py     ASan/UBSan execution + finding parsing
        |-- static_analysis.py cppcheck XML diagnostics
        |-- mutation.py       deterministic mutant generation/execution
        |-- harness.py        GTest-style harness rendering from test bodies
```

Dependencies are listed in `requirements.txt` (FastAPI, Uvicorn, Pydantic, Groq, python-dotenv, pytest, httpx, python-multipart). The frontend uses React 18, React Router 7, Axios, Vite, Tailwind CSS 4, and `@monaco-editor/react`.

## 3. Verified fixture pipeline

### 3.1 Submission and persistence

`POST /verification/runs` accepts a strict JSON body containing only:

- `fixture` (string)
- `function` (string)
- `coverage` (bool, default true)
- `sanitizers` (bool, default true)
- `static` (bool, default true)

Unknown fields, non-object bodies, and malformed bodies are rejected with `400` and the execution-boundary message rather than a generic validation error. The route validates `fixture::function` against `app.verification.fixtures` (`ALLOWED_FIXTURES` plus an explicit function inventory) before queueing.

Jobs are stored in SQLite via `app.verification.job_store.JobStore` (stdlib `sqlite3`, per-operation connection, busy timeout, in-process lock). Default database path is `<WORKSPACE_DIR>/verification_jobs.db`; override with `VERIFICATION_DB_PATH`. Tables:

- `verification_jobs`: fixture, function, options, status, current stage, stages timeline, timestamps, error, and JSON result.
- `mutation_jobs`: parent run id, fixture, function, status, timestamps, error, and JSON result.

On application startup, `job_store.recover_interrupted_jobs` marks orphaned active jobs failed. On-read stale detection defaults to 900 seconds (`VERIFICATION_STALE_JOB_SECONDS`). Active-job caps default to 4 per process (`VERIFICATION_MAX_ACTIVE_JOBS`), returning `429` when exceeded.

A module-level single-worker `ThreadPoolExecutor` serializes verification job execution. Execution is synchronous inside the worker; API callers poll job status.

### 3.2 Verification stages

`app.verification.runner.execute_job` atomically claims a queued job and records these stages:

| Stage | Behavior |
| --- | --- |
| `generate` | Calls Groq (`GROQ_MODEL`, default `openai/gpt-oss-20b`; temperature `0.2`; reasoning effort `low`; `max_completion_tokens=2048`). Requests strict JSON with 5–8 tests covering `functional`, `edge_case`, and `invalid`. Validates schema, target function, count, and categories; retries invalid output up to 3 generation attempts. |
| `screen` | Rejects unsafe tokens (`#include`, `main`, `system`, `popen`, `exec*`, `fork`, file/stream/filesystem, `socket`, `getenv`, `asm`, `__builtin`, etc.) and bodies with no `EXPECT_TRUE/FALSE/EQ/NEAR/THROWS` after comments/literals are stripped. If all tests are rejected, later stages are skipped and the job fails. |
| `compile` | Compiles and runs each accepted test body individually through `executor.compile_and_run`, using `g++ -std=c++17` and bounded compile/run timeouts (defaults 20s/10s). Results are `pass`, `fail`, `crash`, `timeout`, or `compile_error`. |
| `repair` | For compile failures, asks the LLM to repair the single test body for up to 3 rounds per test; each repaired body is re-screened and recompiled. Unresolved tests remain `compile_error`. |
| `execute` | Summarizes executed tests and pass/fail counts. |
| `coverage` | Runs the compiled suite with `--coverage`, then parses target-file gcov output (`gcov` preferred, `llvm-cov gcov` fallback). Reports line %, branch %, and uncovered lines; no coverage if disabled or no compiled tests. |
| `sanitizers` | Runs the compiled suite with `-fsanitize=address,undefined -fno-sanitize-recover=all -O1`. If the platform reports leak detection unsupported, retries with `ASAN_OPTIONS=detect_leaks=0` and records that detail. Parses ASan/UBSan findings. |
| `static` | Runs `cppcheck --enable=warning,performance,portability --xml --xml-version=2` on the fixture source and header only; if `cppcheck` is absent, returns `unavailable` with an explanatory finding. |

Each job's result report contains test rows (including generated test code and statuses), rejected rows, coverage, sanitizer/static details, findings, repair counts, and a verdict summary. Verdict is `passed` only when at least one test passed, no test result is `fail`/`crash`/`timeout`/`compile_error`, and there are no sanitizer findings. Rejected tests are reported in separate rejected/test rows.

All persisted/returned strings are scrubbed by `runner.scrub_text`: `GROQ_API_KEY`/`VERIFICATION_DB_PATH` values and `gsk_...` tokens are redacted; fixture-root paths become relative; other absolute paths and stack-trace lines are sanitized/truncated. Generation errors never persist raw model output.

### 3.3 Mutation testing

`POST /verification/runs/{job_id}/mutations` requires a succeeded parent job whose report includes runnable test code. Runs recorded before test-code storage or without runnable tests return `409`.

`app.verification.mutation`:

- Generates deterministic single-site mutants only inside the target function body, masking comments, string/char literals, and preprocessor lines.
- Uses arithmetic, relational (`<`, `<=`, `>`, `>=`, `==`, `!=`), logical (`&&`, `||`), and integer-constant operators.
- Caps at `MAX_MUTANTS_PER_FUNCTION = 30`.
- Writes each mutant into a fresh temporary directory with the fixture header, runs the existing test bodies via the trusted executor's explicit temp-root path, and classifies each mutant as `killed`, `survived`, `timeout`, or `compile_error`.
- Computes `mutation_score_pct = killed / (killed + survived) * 100`, excluding timeout and compile-error mutants from the denominator while reporting their counts. Survivors include diffs.
- Records `baseline_failing_tests` and sets `baseline_failure_caveat` when the suite already fails or crashes on the unmutated fixture, because mutation kills can then include pre-existing failures rather than mutant-specific kills.

Mutation jobs run in daemon threads and are polled through `GET /verification/mutations/{mutation_id}`. See `benchmarks/results/README.md` for artifact rules.

## 4. API surface

### 4.1 Verification routes (`/verification`, mounted in `app/main.py`)

- `GET /config` — model, default language, supported execution languages (`c`, `cpp`), execution boundary label, trusted fixtures list, and availability of static/coverage/sanitizer tools.
- `GET /fixtures` — allowlisted fixtures and function names.
- `GET /inventory?fixture=<name>` — static fixture function inventory enriched with latest run metadata/coverage/verdict.
- `GET /inventory?repository_id=<id>` — read-only C/C++ repository inventory (caps: 200 files, 500 functions, 1 MiB/file, 4 MiB total); never executes.
- `POST /runs` — queue verification job (`202`).
- `GET /runs` — recent job summaries.
- `GET /runs/{job_id}` — full job status/stages/result.
- `GET /runs/{job_id}/report` — JSON report for succeeded jobs, safe content headers.
- `GET /runs/{job_id}/report/markdown` — Markdown report download for succeeded jobs.
- `POST /runs/{job_id}/mutations` — queue mutation job (`202`).
- `GET /runs/{job_id}/mutations` — mutation jobs for a run.
- `GET /mutations/{mutation_id}` — mutation job status/result.

Invalid fixture/function targets return `404` (or `403` on mutation route) with boundary messages; report endpoints return `409` until the job succeeds.

### 4.2 Legacy, project, repository, and crash routes

- **Generation:** `POST /generate-code`, `POST /generate-tests` call Groq and store project files/metadata in `workspace/`.
- **Projects/reports:** `/projects`, `/projects/{name}`, `/projects/{name}/files`, `/projects/{name}/file/{file_name}`, `/projects/{name}/timeline`, `/reports`, `/reports/{project_name}`.
- **Repository workflow:** `POST /upload-repository` (ZIP only; 100 MB upload cap; 200 MB expanded cap; 5,000 member cap; compression-ratio guard; ZIP path traversal/symlink checks), list/get/delete, `/analyze`, `/tree`, `/context`, `/source-file`, `/index`, `/generate-tests`. Repository analysis is static metadata/language classification; indexing and context retrieval shell out to `codebase-memory-mcp` with timeouts; no repository code is compiled or executed.
- **Retired simulation (`410`):** `POST /execute-tests`, `/generate-report`, `/download-report`, `/repositories/{id}/execute-tests`, `/repositories/{id}/generate-report`, and `GET /repositories/{id}/download-report`. Their `/legacy/...` counterparts return simulated results with `X-Simulated-Results: true`, `Deprecation: true`, `simulated: true`, `deprecated: true`, and a deprecation note.
- **Crash analysis:** `POST /analyze-crash` compiles/runs a built-in C++ sample under `g++`/`lldb` and parses frames; `POST /analyze-crash-report` sends a backtrace to the LLM for structured root-cause output. `POST /analyze-user-crash` and `POST /run-program` return `403` under the untrusted-execution boundary.

## 5. Frontend architecture

- Entry: `frontend/src/App.jsx` sets up routes and `AppLayout` with sidebar navigation.
- Routes: Dashboard (`/`), Run (`/run`, alias `/workspace`), Inventory (`/inventory`), Projects (`/projects`, `/projects/:name`), Reports (`/reports`), Repositories (`/repositories`, `/repositories/:id/explore`), Settings (`/settings`).
- API client: `frontend/src/api/index.js` uses Axios with `baseURL: '/api'`; Vite dev server proxies `/api` to `http://localhost:8000` and strips the prefix (`frontend/vite.config.js`).
- Run view (`frontend/src/pages/Run.jsx`) displays the 8 verification stages, options for coverage/sanitizers/static, result details, and starts/polls mutation runs.
- Dashboard, Inventory, Repositories, Settings, Projects, and Reports pages consume the backend routes described above. `WorkspaceContext` holds workspace/theme settings; no auth/session layer exists.
- There is no frontend test script; `npm run build` is the build verification.

## 6. Workspace and persistence layout

```text
workspace/
├── verification_jobs.db            # SQLite job store (default)
├── <project_name>/                 # Legacy/project artifacts:
│   ├── metadata.json               # status, language, timings, stats
│   ├── generated_code.<ext>
│   ├── gtest.cpp
│   ├── generated_tests.json
│   ├── execution_result.json
│   └── report.txt
└── repo_<uuid>/
    ├── metadata.json
    └── source/                     # Extracted uploaded ZIP files
```

Other directories: `logs/` (runtime logs), `benchmarks/fixtures/` (checked-in trusted fixtures and `SEEDED_BUGS.md`), and `benchmarks/results/` (live/dry-run benchmark artifacts and rules). `SEEDED_BUGS.md` is scoring reference material and must never be included in generation prompts, benchmark inputs, fixture comments, or tests.

## 7. Benchmark pipeline

`scripts/run_benchmark.py` runs every allowlisted `fixture::function` through the production verification runner (`execute_job`) and then deterministic mutation testing (`execute_mutation_suite`):

- **`--mode dry-run` (default):** deterministic fake completion function; no LLM or network access. Writes watermarked artifacts under `benchmarks/results/dry-run/`; excluded from headline numbers.
- **`--mode live`:** production Groq completion path (`openai/gpt-oss-20b` by default; temperature `0.2`; low reasoning; `2048` cap). Only JS runs this personally with his own key. Writes `benchmarks/results/benchmark-live-<UTC timestamp>.{json,md}`.
- **Scoring:** seeded-bug fixes are stored only in the runner and applied after generation; outcomes on corrected variants determine whether a generated test caught a seeded fault. Failures stay in output, no function is rerun/cherry-picked, `n=1` per function, and cost is `not measured` because the completion wrapper exposes no usage/cost data.

The recorded live artifact is `benchmarks/results/benchmark-live-20261226T180847827016Z.{json,md}`; the README derives its headline and per-function table from it. Tool availability in that run: `g++`, `gcov`, `lldb` present; `cppcheck` and `llvm-cov` absent. Known limitations (missed seeded faults, `fnv1a_hash` oracle weakness, signed-overflow UB findings, `baseline_failure_caveat` rows) are documented in `README.md` and `benchmarks/results/README.md`.

## 8. Safety, configuration, and checks

- **Configuration:** `app/config.py` defines `WORKSPACE_DIR`, `LOGS_DIR`, `GROQ_MODEL` default, supported generation languages (`c`, `cpp`, `python`, `java`, `javascript`, `react`), CORS origins (`localhost:5173`, `localhost:5175`), upload/extraction limits, and repository ignore directories.
- **Secrets:** `GROQ_API_KEY` is read from the environment at call time and scrubbed from errors/responses; `.env` is gitignored. Never log or commit key values.
- **Native tools:** `g++` + `gcov` are required for real fixture verification; `cppcheck` and `llvm-cov` are optional and reported unavailable when absent; `lldb` is required for crash backtrace extraction.
- **Checks:** `python -m pytest -q` for backend/unit tests; `npm run build` in `frontend/` for the console. GitHub Actions (`.github/workflows/python-app.yml`) runs both on pushes and pull requests for `main` and `v2-verification`, with mocked LLM calls and no API key required.
- **Known gaps:** no sandbox/Docker, no authentication/authorization, no multi-language real execution beyond C++17 trusted fixtures, no deployment setup, limited mutation operator set, and no production hardening for public exposure.

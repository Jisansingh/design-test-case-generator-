# AI Testing Studio

AI Testing Studio is a local FastAPI + React workspace for generating tests with an LLM and verifying them against checked-in C++17 benchmark fixtures. The verified path generates tests, compiles and runs them natively, measures coverage, runs AddressSanitizer/UndefinedBehaviorSanitizer, optionally runs `cppcheck`, and can run deterministic mutation testing on the trusted fixtures.

The product UI is titled **AI Testing Studio**; the FastAPI application title is **AI Test Generator API**. An older keyword-based workflow remains available only under `/legacy/...` and is explicitly marked simulated. It is never real test execution and is not part of the verified pipeline.

> **Execution boundary:** Only the four allowlisted fixtures under `benchmarks/fixtures/` may be compiled or executed. Uploaded or imported repositories, pasted code, and arbitrary paths are inventory/analysis only. There is **no sandbox and no authentication** yet; native tests run on the host. Do not expose this application publicly or run untrusted code with it. The generated-code text screen is a narrow safeguard, not a sandbox. See [Security and limitations](#security-and-limitations).

---

## What works today

### Verified fixture workflow

The current v2 verification path is limited to four checked-in C++17 fixtures with **22 functions**:

| Fixture | Functions |
| --- | --- |
| `calculator` (7) | `add`, `subtract`, `multiply`, `divide`, `factorial`, `is_prime`, `clamp` |
| `string_utils` (5) | `reverse_string`, `count_vowels`, `is_palindrome`, `trim`, `starts_with` |
| `date_utils` (5) | `is_leap_year`, `days_in_month`, `is_valid_date`, `day_of_year`, `weekday` |
| `encoding_utils` (5) | `caesar_cipher`, `run_length_encode`, `hex_encode`, `fnv1a_hash`, `is_valid_parentheses` |

For a selected `fixture::function`, a verification run executes these stages:

1. **Generate** 5–8 C++17 test bodies as strict JSON using Groq (`GROQ_MODEL`; default `openai/gpt-oss-20b`; temperature `0.2`, reasoning effort `low`, completion cap `2048`).
2. **Screen** generated bodies before compilation. Unsafe tokens (for example `system`, `popen`, `fork`, `socket`, file/stream access, inline asm) and vacuous tests with no `EXPECT_*` assertion are rejected.
3. **Compile** each accepted test against the trusted fixture with `g++` (`-std=c++17`).
4. **Repair** compile failures with the LLM, up to 3 rounds per test; repairs are re-screened.
5. **Execute** the compiled tests with bounded compile/run timeouts.
6. **Coverage** via `gcov` (or `llvm-cov gcov` if available), reporting target-file line and branch coverage.
7. **Sanitizers** using ASan/UBSan (`-fsanitize=address,undefined -fno-sanitize-recover=all -O1`). On platforms where leak detection is unsupported, the run retries with `ASAN_OPTIONS=detect_leaks=0` and records that detail.
8. **Static analysis** with `cppcheck` when installed; otherwise the stage reports `unavailable`.

A run's verdict is `passed` only when at least one test passed, no test result is `fail`, `crash`, `timeout`, or `compile_error`, and there are no sanitizer findings. Rejected tests are reported separately. Results are persisted in SQLite and exposed through `/verification/...` routes, including JSON and Markdown reports.

After a succeeded verification run, **mutation testing** can be requested for the same `fixture::function`. The deterministic engine applies arithmetic, relational, logical, and integer-constant mutations inside the target function body only, caps at 30 mutants per function, and executes each mutant against the run's compiled test bodies. Mutation score is `killed / (killed + survived)`; `timeout` and `compile_error` mutants are reported separately and excluded from that denominator.

### Live benchmark snapshot (n=1)

These are real results from one live Groq run, recorded by JS on **2026-12-26** (UTC) and stored in [`benchmarks/results/benchmark-live-20261226T180847827016Z.json`](benchmarks/results/benchmark-live-20261226T180847827016Z.json) and [`.md`](benchmarks/results/benchmark-live-20261226T180847827016Z.md). Every number below is derived from that artifact.

**Headline:**

- **145 tests generated** across **22 functions / 4 fixtures**
- **138/145 (95.2%) compiled on the first try**
- **144/145 (99.3%) compiled after repair** (10 repair rounds total)
- **3/5 seeded bugs caught**
- **10/22 verification verdicts passed; 12 failed** (125 test outcomes passed, 19 failed, 1 unrepaired compile error)
- **`n=1` per function**; failures are included; no function was rerun or cherry-picked
- **Cost:** not measured (the production completion wrapper does not expose API usage/cost data)

Run metadata: branch `v2-verification`, HEAD `bc67bc2`, model `openai/gpt-oss-20b`, temperature `0.2`, reasoning effort `low`, completion cap `2048`. Tool availability in that run: `g++`, `gcov`, `lldb` present; `cppcheck` and `llvm-cov` absent. Static analysis therefore reported `unavailable` on all 22 rows.

#### Per-function results

`Pass/Fail/CE` counts pass, fail, and unrepaired compile-error test outcomes. `Mutants K/S/T/CE` counts killed/survived/timeout/compile-error mutants. `Baseline caveat` marks rows carrying `baseline_failure_caveat` (see below).

| Fixture::Function | Tests | 1st-try compile | After repair | Repair rounds | Pass/Fail/CE | Verdict | Line % / Branch % | Mutants K/S/T/CE | Mutation score | Baseline caveat | Seeded caught |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | --- | ---: |
| `calculator::add` | 6 | 6/6 (100.0%) | 6/6 | 0 | 6/0/0 | failed | 5.3% / 0.0% | 1/0/0/0 | 100.0% | — | — |
| `calculator::subtract` | 7 | 7/7 (100.0%) | 7/7 | 0 | 7/0/0 | failed | 5.3% / 0.0% | 1/0/0/0 | 100.0% | — | — |
| `calculator::multiply` | 6 | 6/6 (100.0%) | 6/6 | 0 | 6/0/0 | passed | 5.3% / 0.0% | 1/0/0/0 | 100.0% | — | — |
| `calculator::divide` | 6 | 6/6 (100.0%) | 6/6 | 0 | 5/1/0 | failed | 10.5% / 12.5% | 2/0/0/0 | 100.0% | yes | — |
| `calculator::factorial` | 6 | 5/6 (83.3%) | 6/6 | 1 | 5/1/0 | failed | 21.1% / 20.8% | 7/0/0/0 | 100.0% | yes | — |
| `calculator::is_prime` | 6 | 6/6 (100.0%) | 6/6 | 0 | 6/0/0 | passed | 23.7% / 25.0% | 10/0/0/0 | 100.0% | — | — |
| `calculator::clamp` | 7 | 7/7 (100.0%) | 7/7 | 0 | 7/0/0 | passed | 23.7% / 29.2% | 0/3/0/0 | 0.0% | — | — |
| `date_utils::is_leap_year` | 6 | 6/6 (100.0%) | 6/6 | 0 | 6/0/0 | passed | 9.8% / 10.9% | 16/2/0/0 | 88.9% | — | 0/1 |
| `date_utils::days_in_month` | 5 | 5/5 (100.0%) | 5/5 | 0 | 5/0/0 | passed | 34.1% / 34.8% | 19/11/0/0 | 63.3% | — | — |
| `date_utils::is_valid_date` | 8 | 8/8 (100.0%) | 8/8 | 0 | 8/0/0 | passed | 41.5% / 41.3% | 10/10/0/0 | 50.0% | — | — |
| `date_utils::day_of_year` | 8 | 8/8 (100.0%) | 8/8 | 0 | 8/0/0 | passed | 61.0% / 58.7% | 3/0/0/0 | 100.0% | — | — |
| `date_utils::weekday` | 5 | 5/5 (100.0%) | 5/5 | 0 | 5/0/0 | passed | 61.0% / 45.7% | 12/17/0/1 | 41.4% | — | — |
| `encoding_utils::caesar_cipher` | 7 | 7/7 (100.0%) | 7/7 | 0 | 7/0/0 | passed | 25.5% / 19.7% | 20/6/0/4 | 76.9% | — | — |
| `encoding_utils::run_length_encode` | 6 | 6/6 (100.0%) | 6/6 | 0 | 5/1/0 | failed | 21.6% / 15.2% | 9/0/0/0 | 100.0% | yes | — |
| `encoding_utils::hex_encode` | 7 | 7/7 (100.0%) | 7/7 | 0 | 6/1/0 | failed | 15.7% / 9.1% | 5/0/0/0 | 100.0% | yes | — |
| `encoding_utils::fnv1a_hash` | 5 | 5/5 (100.0%) | 5/5 | 0 | 1/4/0 | failed | 11.8% / 3.0% | 5/0/0/2 | 100.0% | yes | — |
| `encoding_utils::is_valid_parentheses` | 8 | 2/8 (25.0%) | 7/8 | 9 | 7/0/1 | failed | 25.5% / 25.8% | 7/3/0/0 | 70.0% | — | 0/1 |
| `string_utils::reverse_string` | 6 | 6/6 (100.0%) | 6/6 | 0 | 1/5/0 | failed | 24.2% / 16.7% | 6/0/0/0 | 100.0% | yes | 1/1 |
| `string_utils::count_vowels` | 7 | 7/7 (100.0%) | 7/7 | 0 | 6/1/0 | failed | 24.2% / 40.0% | 10/0/0/2 | 100.0% | yes | — |
| `string_utils::is_palindrome` | 8 | 8/8 (100.0%) | 8/8 | 0 | 5/3/0 | failed | 27.3% / 20.0% | 16/0/0/0 | 100.0% | yes | 1/1 |
| `string_utils::trim` | 8 | 8/8 (100.0%) | 8/8 | 0 | 6/2/0 | failed | 18.2% / 6.7% | 1/0/0/0 | 100.0% | yes | 1/1 |
| `string_utils::starts_with` | 7 | 7/7 (100.0%) | 7/7 | 0 | 7/0/0 | passed | 6.1% / 6.7% | 5/0/0/0 | 100.0% | — | — |

#### What these numbers do not claim

- **No averaged mutation score is reported.** Mutation scores above are per-function snapshots from this single run. Across the 22 rows the engine generated 227 mutants: 166 killed, 52 survived, 9 compile-error, and 0 timeout.
- **`baseline_failure_caveat`:** 9 rows (`calculator::divide`, `calculator::factorial`, `encoding_utils::run_length_encode`, `encoding_utils::hex_encode`, `encoding_utils::fnv1a_hash`, `string_utils::reverse_string`, `string_utils::count_vowels`, `string_utils::is_palindrome`, `string_utils::trim`) have suites that already fail on the unmutated fixture. For those rows, mutation kills can count pre-existing failures rather than mutant-specific detection, so their mutation scores are not independent mutation-detection rates. The raw JSON records `baseline_failure_caveat` on each affected row.
- **Seeded faults missed (2 of 5):**
  - `date_utils::is_leap_year` — the Gregorian 400-year-rule seeded fault was **not caught**; the verification verdict was `passed` (0/1 seeded bug caught).
  - `encoding_utils::is_valid_parentheses` — the bracket-type matching seeded fault was **not caught** (0/1). The row's `failed` verdict came from 1 unrepaired compile error after 9 repair rounds, not from detecting the seeded fault.
- **Seeded faults caught (3 of 5):** `string_utils::reverse_string`, `string_utils::is_palindrome`, and `string_utils::trim`.
- **Oracle weakness on `encoding_utils::fnv1a_hash`:** 4 of 5 generated tests fail on the correct fixture because their expected FNV-1a hash constants are wrong. The 100.0% mutation score is affected by `baseline_failure_caveat` and is not evidence of strong oracle quality.
- **Signed-overflow undefined behavior still occurs:** UBSan reported signed integer overflow for generated tests on `calculator::add`, `calculator::subtract`, and `calculator::factorial`, even though the generation prompt forbids expecting/testing undefined behavior. Those sanitizer findings cause failed verdicts on rows whose individual test outcomes otherwise passed (`add` 6/0, `subtract` 7/0); `factorial` has the sanitizer finding plus one failed `EXPECT_THROWS(factorial(21))` test.
- **Optional tools were unavailable:** `cppcheck` (static analysis) and `llvm-cov` were not installed; coverage came from `gcov`. Static-analysis rows are `unavailable`, not clean passes.
- **`n=1` and cost not measured:** this is one sampled run per function, not a guarantee of repeatability or a production benchmark. Failures remain in the results. Dry-run artifacts under `benchmarks/results/dry-run/` use a deterministic fake LLM and are excluded from these headline numbers.

The benchmark framing and artifact rules are documented in [`benchmarks/results/README.md`](benchmarks/results/README.md).

### Legacy and inventory workflows

The repository also retains the earlier single-file and repository-assisted workflows:

- **Code generation:** `POST /generate-code` generates source code in C, C++, Python, Java, JavaScript, or React and saves project artifacts.
- **Test-case generation:** `POST /generate-tests` (and repository-scoped `/repositories/{id}/generate-tests`) asks the LLM for categorized test cases (functional, edge cases, security). Repository analysis/indexing/context retrieval uses ZIP upload metadata and the optional `codebase-memory-mcp` CLI; uploaded repository code is never compiled or executed.
- **Legacy simulation:** The original keyword-based test execution and report endpoints are retired at the unversioned paths with HTTP `410` (`/execute-tests`, `/generate-report`, `/download-report`, plus repository equivalents). They remain only under `/legacy/...`, where responses carry `X-Simulated-Results: true`, `Deprecation: true`, `simulated: true`, and `deprecated: true`. Simulated PASS/FAIL results are not verified test outcomes.
- **Crash analysis:** `/analyze-crash` compiles a built-in C++ sample with debug symbols and extracts a backtrace with LLDB; `/analyze-crash-report` asks the LLM to analyze a supplied backtrace. `/analyze-user-crash` and `/run-program` are denied (`403`) under the trusted-execution boundary.

---

## Quickstart

### Prerequisites

- Python 3.13+ (validated with Python 3.13.5)
- Node.js + npm for the React console (validated with Node v24)
- `g++` with C++17 support and `gcov` for real fixture verification
- `lldb` for crash backtrace extraction
- Optional: `cppcheck` for static analysis (without it, the static stage reports `unavailable`)
- Optional: `codebase-memory-mcp` CLI for repository indexing and context retrieval

### Backend

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Add your own Groq API key; .env is gitignored. Never commit a real key.
printf 'GROQ_API_KEY=%s\n' '<your-groq-api-key>' > .env

uvicorn app.main:app --reload --port 8000
```

The API runs at `http://127.0.0.1:8000`; interactive API docs are at `http://127.0.0.1:8000/docs` and `http://127.0.0.1:8000/redoc`.

### Frontend

```bash
cd frontend
npm install
npm run dev
```

The console runs at `http://localhost:5173` and Vite proxies `/api` to `http://localhost:8000`. The production build check is:

```bash
cd frontend
npm run build
```

There is no frontend test script; `npm run build` is the available frontend check. The console routes are Dashboard (`/`), Run (`/run`, alias `/workspace`), Inventory (`/inventory`), Projects (`/projects`, `/projects/:name`), Reports (`/reports`), Repositories (`/repositories`, `/repositories/:id/explore`), and Settings (`/settings`).

### Run checks

```bash
source venv/bin/activate
python -m pytest -q
```

The test suite mocks Groq calls and requires no Groq API key; local crash tests require `g++` and `lldb`, while verification tests require `g++`/`gcov` for native stages and report unavailable tools honestly when absent.

GitHub Actions (`.github/workflows/python-app.yml`) runs this offline backend suite (including the native fixture integration tests) and the frontend production build on pushes and pull requests for `main` and `v2-verification`. No live Groq calls or repository secrets are used in CI.

### Reproduce or extend the benchmark

```bash
source venv/bin/activate

# Offline tooling proof: deterministic fake LLM, no network/API calls.
# Output goes under benchmarks/results/dry-run/ and is excluded from headline numbers.
python3 scripts/run_benchmark.py --mode dry-run

# LIVE RUN: only JS runs this personally with his own GROQ_API_KEY.
# Writes benchmarks/results/benchmark-live-<UTC timestamp>.{json,md}; failures stay in.
python3 scripts/run_benchmark.py --mode live
```

The benchmark runner calls the production verification path (`app.verification.runner.execute_job`) and mutation engine for every allowlisted function, then scores seeded bugs only after generation by comparing outcomes against corrected fixture variants. Seeded-bug scoring data is never placed in generation prompts or fixture copies. A new live run is a new artifact; do not rerun or cherry-pick functions to replace the recorded run.

---

## Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `GROQ_API_KEY` | none (required for LLM routes/benchmark live) | Groq API key. Read at call time; never logged or persisted. |
| `GROQ_MODEL` | `openai/gpt-oss-20b` | Groq model used by code/test/crash generation and verification. |
| `WORKSPACE_DIR` | `workspace` | Project, repository, and default SQLite job-store directory. |
| `LOGS_DIR` | `logs` | Application logs directory. |
| `VERIFICATION_DB_PATH` | `<WORKSPACE_DIR>/verification_jobs.db` | SQLite database for verification and mutation jobs. |
| `VERIFICATION_STALE_JOB_SECONDS` | `900` | Age after which an interrupted active job is marked failed on read. |
| `VERIFICATION_MAX_ACTIVE_JOBS` | `4` | Active verification/mutation job cap per process; extra jobs receive `429`. |

Secrets belong in `.env` (gitignored) or your shell environment. Do not commit `.env` or print key values.

---

## API overview

### Verified fixture routes (`/verification`)

| Method and path | Purpose |
| --- | --- |
| `GET /verification/config` | Runtime model, trusted fixtures, execution boundary, and tool availability. |
| `GET /verification/fixtures` | Allowlisted fixtures and static function inventory. |
| `GET /verification/inventory?fixture=<name>` or `?repository_id=<id>` | Read-only function/file inventory; repository inventory is never executed. |
| `POST /verification/runs` | Queue a trusted-fixture verification job. Body may contain only `fixture`, `function`, `coverage`, `sanitizers`, `static`; returns `202`. |
| `GET /verification/runs` | List recent verification jobs. |
| `GET /verification/runs/{job_id}` | Job status, stage timeline, and report. |
| `GET /verification/runs/{job_id}/report` | JSON report for a succeeded job. |
| `GET /verification/runs/{job_id}/report/markdown` | Markdown report for a succeeded job. |
| `POST /verification/runs/{job_id}/mutations` | Queue mutation testing for a succeeded run (`202`). |
| `GET /verification/runs/{job_id}/mutations` | List mutation jobs for a run. |
| `GET /verification/mutations/{mutation_id}` | Mutation job status, score, survivors, and counts. |

Unknown fields, arbitrary paths, and non-fixture execution targets are rejected at the API boundary (`400`/`403`/`404` as appropriate). Jobs run through a single serialized worker in-process.

### Other routes

- **Projects/reports:** `/projects`, `/projects/{name}`, `/projects/{name}/files`, `/projects/{name}/file/{file_name}`, `/projects/{name}/timeline`, `/reports`, `/reports/{project_name}`.
- **Repositories:** `POST /upload-repository` (ZIP only; 100 MB upload cap, 200 MB expanded cap, 5,000 member cap, compression-ratio guard), list/get/delete, `/analyze`, `/tree`, `/context`, `/source-file`, `/index`, and `/generate-tests`. These are inventory/analysis/generation routes; repository code is not executed.
- **LLM/crash helpers:** `POST /generate-code`, `POST /generate-tests`, `POST /analyze-crash`, `POST /analyze-crash-report`.
- **Retired/denied:** `POST /execute-tests`, `/generate-report`, `/download-report`, `/repositories/{id}/execute-tests`, `/repositories/{id}/generate-report`, and `GET /repositories/{id}/download-report` return `410`; `/analyze-user-crash` and `/run-program` return `403`.

---

## Project structure

```text
ai-test-generator/
├── app/
│   ├── main.py                  # FastAPI app, legacy/project/repo/crash routes, verification router mount
│   ├── config.py                # Model default, paths, supported languages, upload limits
│   ├── llm_service.py           # Groq code/test generation
│   ├── crash_service.py         # Native crash sample compile + LLDB backtrace
│   ├── crash_ai_service.py      # LLM crash-report analysis
│   ├── repository_service.py    # ZIP upload safety, analysis, CBM indexing/context
│   ├── indexing_service.py      # codebase-memory-mcp CLI indexing wrapper
│   ├── workspace_manager.py     # Project directories, metadata, files
│   └── verification/
│       ├── routes.py            # /verification API
│       ├── runner.py            # Stage orchestration, report/verdict, scrubbing
│       ├── generation.py        # Strict JSON test generation, repair, safety/vacuity screen
│       ├── executor.py          # Trusted-fixture compile/run with bounded timeouts
│       ├── fixtures.py          # Allowlist, inventory, function extraction
│       ├── coverage.py          # gcov/llvm-cov target-file coverage
│       ├── sanitizers.py        # ASan/UBSan execution and finding parsing
│       ├── static_analysis.py   # cppcheck integration
│       ├── mutation.py          # Deterministic mutation engine and jobs
│       ├── job_store.py         # SQLite job persistence
│       └── harness.py           # Generated GTest-like harness rendering
├── benchmarks/
│   ├── fixtures/                # 4 trusted fixtures + SEEDED_BUGS.md (never prompt input)
│   └── results/                 # Live artifacts, dry-run artifacts, result rules
├── frontend/                    # React + Vite + Tailwind console
├── scripts/
│   ├── run_benchmark.py         # Honest live/dry-run benchmark runner
│   └── run_verification_spike.py
├── tests/                       # Pytest suite (API, verification, benchmark, crash, repository)
├── docs/Architecture.md         # Current architecture, flows, and boundaries
├── requirements.txt
└── README.md
```

No Docker configuration, deployment setup, authentication, or broad multi-language real execution exists in this repository at this stage. The app is intended for local development and controlled fixture verification.

---

## Architecture

See [`docs/Architecture.md`](docs/Architecture.md) for the component map, verification and mutation job lifecycle, persistence, API surface, repository/legacy workflows, safety boundaries, and frontend structure.

---

## Security and limitations

- **No sandbox / no auth:** Generated C++ tests and trusted fixtures execute natively on the host as the current user. The trusted-fixture allowlist prevents uploaded repository code from entering the native execution path, but it is not an operating-system sandbox. Do not deploy publicly or allow untrusted users/code to trigger native execution.
- **Text screen is not a sandbox:** `app/verification/generation.py` rejects specific risky tokens and vacuous tests before compilation, and `executor.py` confines paths to checked-in fixtures (or explicitly trusted temp dirs for mutation). A determined test body could still contain native C++ constructs; only trusted fixture sources are run.
- **Legacy simulation:** `app/execution_service.py` keyword simulation is not real execution. It is available only at `/legacy/...` with explicit simulated markers and is not used by the verified pipeline.
- **Real execution scope is narrow:** Real compilation/execution currently targets C++17 trusted fixtures only. C, Python, Java, JavaScript, and React remain generation/inventory-only. Mutation testing uses a small operator set capped at 30 mutants per function.
- **Benchmark limits:** The recorded live result is `n=1` per function, cost is not measured, static analysis was unavailable, 2 of 5 seeded bugs were missed, FNV-1a tests had weak/wrong expected-hash oracles, and signed-overflow UB appeared on 3 `calculator` rows despite prompt instructions. The 9 rows with `baseline_failure_caveat` have suites failing on the unmodified fixture, so mutation kills there may reflect pre-existing failures rather than mutant detection.
- **No external code execution via repositories/crash routes:** Repository upload, analysis, indexing, and context retrieval are read-only/inventory operations; `/analyze-user-crash` and `/run-program` are explicitly denied.
- **No Docker/deployment/auth:** Docker, deployment, and authentication are not implemented. CI runs offline backend tests and the frontend build only; it does not deploy or call live LLM APIs.

---

## Contributors

- **Jisan Singh**

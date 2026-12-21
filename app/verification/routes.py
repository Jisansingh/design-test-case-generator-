"""Verification API routes: trusted fixtures, inventory, and async jobs.

Execution boundaries are enforced before request validation:

- Only static allowlisted checked-in fixtures can be executed.
- ``POST /verification/runs`` accepts only the five run fields; unknown keys,
  malformed bodies, and arbitrary source/paths are rejected with the boundary
  message instead of a generic validation error.
- Repository inventory is read-only metadata/text extraction and never runs.
- Job records are persisted in the local SQLite job store; reports are only
  served for succeeded jobs with safe content types and headers.
"""

from __future__ import annotations

import os
import shutil
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.config import get_groq_model
from app.responses import success_response
from app.schemas_verification import VerificationRunRequest
from app.verification import fixtures, job_store, mutation, runner

router = APIRouter(prefix="/verification", tags=["verification"])

EXECUTION_BOUNDARY_MESSAGE = (
    "Execution is limited to trusted checked-in fixtures until a sandbox exists. "
    "Uploaded repositories, imported repositories, pasted code and arbitrary paths "
    "are inventory-only and are not executed."
)

_ALLOWED_RUN_FIELDS = ("fixture", "function", "coverage", "sanitizers", "static")
_ALLOWED_RUN_FIELDS_TEXT = "fixture, function, coverage, sanitizers, static"
_BAD_RUN_BODY_DETAIL = (
    EXECUTION_BOUNDARY_MESSAGE + f" Allowed fields: {_ALLOWED_RUN_FIELDS_TEXT}."
)
_UNKNOWN_JOB_DETAIL = "Verification job not found"
_REPORT_NOT_READY_DETAIL = "Report is not available until the job succeeds"
_ACTIVE_JOBS_DETAIL = (
    "Too many verification jobs in progress. Wait for a running job to finish "
    "before starting another."
)
_DEFAULT_MAX_ACTIVE_JOBS = 4
_STORE_UNAVAILABLE_DETAIL = "Verification job store is unavailable"
_INVENTORY_QUERY_DETAIL = "Provide exactly one of 'fixture' or 'repository_id'."


def _scrub_value(value: Any) -> Any:
    """Recursively scrub strings in returned JSON payloads."""
    if isinstance(value, str):
        return runner.scrub_text(value, limit=runner.MAX_FIELD_CHARS)
    if isinstance(value, dict):
        return {key: _scrub_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub_value(item) for item in value]
    return value


def _max_active_jobs() -> int:
    """Read the active-job cap from the environment at request time."""
    raw = os.getenv("VERIFICATION_MAX_ACTIVE_JOBS")
    if raw is None or not raw.strip():
        return _DEFAULT_MAX_ACTIVE_JOBS
    try:
        value = int(raw.strip())
    except ValueError:
        return _DEFAULT_MAX_ACTIVE_JOBS
    if value < 0:
        return _DEFAULT_MAX_ACTIVE_JOBS
    return value


def _store():
    try:
        return job_store.get_store()
    except job_store.JobStoreError:
        raise HTTPException(
            status_code=500, detail=_STORE_UNAVAILABLE_DETAIL
        ) from None


def _store_call(method_name: str, *args):
    store = _store()
    try:
        return getattr(store, method_name)(*args)
    except job_store.JobStoreError:
        raise HTTPException(
            status_code=500, detail=_STORE_UNAVAILABLE_DETAIL
        ) from None


async def _parse_run_request(request: Request) -> VerificationRunRequest:
    """Parse and validate the run body without a generic 422 boundary leak."""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail=_BAD_RUN_BODY_DETAIL) from None
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail=_BAD_RUN_BODY_DETAIL)
    extra_keys = set(body) - set(_ALLOWED_RUN_FIELDS)
    if extra_keys:
        raise HTTPException(status_code=400, detail=_BAD_RUN_BODY_DETAIL)
    try:
        payload = VerificationRunRequest.model_validate(body, strict=True)
    except ValidationError:
        raise HTTPException(status_code=400, detail=_BAD_RUN_BODY_DETAIL) from None
    if payload.model_extra:
        raise HTTPException(status_code=400, detail=_BAD_RUN_BODY_DETAIL)
    return payload


def _available_fixture_names() -> str:
    names = [item["name"] for item in fixtures.list_fixtures()]
    return ", ".join(names)


def _available_function_names(fixture: str) -> str:
    data = fixtures.get_fixture(fixture)
    if data is None:
        return ""
    return ", ".join(entry["name"] for entry in data["functions"])


@router.get("/config")
def verification_config():
    data = {
        "model": get_groq_model(),
        "default_language": "cpp",
        "supported_languages": ["c", "cpp"],
        "execution_boundary": "trusted_fixtures_only",
        "trusted_fixtures": [item["name"] for item in fixtures.list_fixtures()],
        "static_analysis_available": shutil.which("cppcheck") is not None,
        "coverage_available": (
            shutil.which("gcov") is not None or shutil.which("llvm-cov") is not None
        ),
        "sanitizers_available": shutil.which("g++") is not None,
    }
    return success_response(
        data=_scrub_value(data), message="Verification config retrieved"
    )


@router.get("/fixtures")
def list_verification_fixtures():
    data = _scrub_value(fixtures.list_fixtures())
    return success_response(
        data=data, message=f"Found {len(data)} trusted fixtures"
    )


@router.get("/inventory")
def verification_inventory(
    fixture: str | None = None, repository_id: str | None = None
):
    if (fixture is None) == (repository_id is None):
        raise HTTPException(status_code=400, detail=_INVENTORY_QUERY_DETAIL)
    if fixture is not None:
        try:
            data = fixtures.inventory_fixture(fixture)
        except fixtures.FixtureNotFoundError as exc:
            raise HTTPException(
                status_code=404,
                detail=runner.scrub_text(str(exc), limit=200),
            ) from None
        history = _store_call("latest_jobs_for_fixture", fixture)
        for entry in data.get("functions", []):
            fn_hist = history.get(entry.get("name"))
            if fn_hist:
                entry.update(fn_hist)
            else:
                entry.update(
                    {
                        "last_run_id": None,
                        "last_run_at": None,
                        "last_run_status": None,
                        "verdict": None,
                        "line_coverage_pct": None,
                    }
                )
        return success_response(
            data=_scrub_value(data), message="Fixture inventory retrieved"
        )
    try:
        data = fixtures.inventory_repository(repository_id)
    except fixtures.RepositoryNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail=runner.scrub_text(str(exc), limit=200),
        ) from None
    for entry in data.get("functions", []):
        entry.update(
            {
                "last_run_id": None,
                "last_run_at": None,
                "last_run_status": None,
                "verdict": None,
                "line_coverage_pct": None,
            }
        )
    return success_response(
        data=_scrub_value(data), message="Repository inventory retrieved"
    )


@router.post("/runs", status_code=202)
async def create_verification_run(request: Request):
    payload = await _parse_run_request(request)

    fixture_name = payload.fixture
    function_name = payload.function
    try:
        fixtures.resolve_function(fixture_name, function_name)
    except fixtures.FixtureNotFoundError:
        names = _available_fixture_names()
        safe_fixture = runner.scrub_text(fixture_name, limit=200)
        raise HTTPException(
            status_code=404,
            detail=(
                f"Unknown fixture '{safe_fixture}'. Only trusted checked-in "
                f"fixtures can be executed: {names}. Uploaded repositories and "
                "arbitrary paths are inventory-only until a sandbox exists."
            ),
        ) from None
    except fixtures.FunctionNotFoundError:
        names = _available_function_names(fixture_name)
        safe_fixture = runner.scrub_text(fixture_name, limit=200)
        safe_function = runner.scrub_text(function_name, limit=200)
        raise HTTPException(
            status_code=404,
            detail=(
                f"Unknown function '{safe_function}' for fixture "
                f"'{safe_fixture}'. Available functions: {names}."
            ),
        ) from None

    active_jobs = _store_call("count_active_jobs")
    if active_jobs >= _max_active_jobs():
        raise HTTPException(status_code=429, detail=_ACTIVE_JOBS_DETAIL)

    options = {
        "coverage": payload.coverage,
        "sanitizers": payload.sanitizers,
        "static": payload.static,
    }
    job = _store_call("create_job", fixture_name, function_name, options)
    job_id = job["id"]
    runner.submit_job(job_id)
    data = {
        "job_id": job_id,
        "status": "queued",
        "poll_url": f"/verification/runs/{job_id}",
    }
    return success_response(
        data=_scrub_value(data), message="Verification job accepted"
    )


@router.get("/runs")
def list_verification_runs(limit: int = Query(default=20, ge=1, le=50)):
    jobs = _store_call("list_jobs", limit)
    data = _scrub_value(jobs)
    return success_response(
        data=data, message=f"Found {len(data)} verification jobs"
    )


def _require_valid_job_id(job_id: str) -> None:
    if not job_store.is_valid_job_id(job_id):
        raise HTTPException(status_code=404, detail=_UNKNOWN_JOB_DETAIL)


@router.get("/runs/{job_id}")
def get_verification_run(job_id: str):
    _require_valid_job_id(job_id)
    job = _store_call("get_job", job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=_UNKNOWN_JOB_DETAIL)
    return success_response(
        data=_scrub_value(job), message="Verification job retrieved"
    )


def _get_succeeded_report(job_id: str) -> dict:
    _require_valid_job_id(job_id)
    job = _store_call("get_job", job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=_UNKNOWN_JOB_DETAIL)
    result = job.get("result")
    if job.get("status") != "succeeded" or not isinstance(result, dict):
        raise HTTPException(status_code=409, detail=_REPORT_NOT_READY_DETAIL)
    return result


@router.get("/runs/{job_id}/report")
def get_verification_report(job_id: str):
    report = _scrub_value(_get_succeeded_report(job_id))
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": (
            f'attachment; filename="verification-report-{job_id}.json"'
        ),
    }
    return JSONResponse(content=report, media_type="text/plain", headers=headers)


@router.get("/runs/{job_id}/report/markdown")
def get_verification_report_markdown(job_id: str):
    report = _get_succeeded_report(job_id)
    markdown = runner.scrub_text(runner.render_markdown(report), limit=None)
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": (
            f'attachment; filename="verification-report-{job_id}.md"'
        ),
    }
    return Response(
        content=markdown, media_type="text/markdown", headers=headers
    )


@router.post("/runs/{job_id}/mutations", status_code=202)
def create_mutation_run(job_id: str):
    _require_valid_job_id(job_id)
    vjob = _store_call("get_job", job_id)
    if vjob is None:
        raise HTTPException(status_code=404, detail=_UNKNOWN_JOB_DETAIL)
    if vjob.get("status") != "succeeded" or not isinstance(vjob.get("result"), dict):
        raise HTTPException(
            status_code=409,
            detail="Mutation testing requires a succeeded verification run",
        )
    fixture_name = vjob["fixture"]
    function_name = vjob["function"]
    try:
        fixtures.resolve_function(fixture_name, function_name)
    except (fixtures.FixtureNotFoundError, fixtures.FunctionNotFoundError):
        raise HTTPException(
            status_code=403,
            detail=EXECUTION_BOUNDARY_MESSAGE,
        ) from None

    try:
        mutation._extract_runnable_suite(vjob)
    except ValueError as exc:
        raise HTTPException(
            status_code=409,
            detail=runner.scrub_text(str(exc), limit=300),
        ) from None

    active = _store_call("count_active_mutation_jobs")
    if active >= _max_active_jobs():
        raise HTTPException(status_code=429, detail=_ACTIVE_JOBS_DETAIL)

    mjob = _store_call("create_mutation_job", job_id, fixture_name, function_name)
    mutation_id = mjob["id"]
    mutation.submit_mutation_job(mutation_id)
    data = {
        "mutation_id": mutation_id,
        "run_id": job_id,
        "status": "queued",
        "poll_url": f"/verification/mutations/{mutation_id}",
    }
    return success_response(
        data=_scrub_value(data), message="Mutation job accepted"
    )


@router.get("/runs/{job_id}/mutations")
def list_run_mutations(job_id: str):
    _require_valid_job_id(job_id)
    vjob = _store_call("get_job", job_id)
    if vjob is None:
        raise HTTPException(status_code=404, detail=_UNKNOWN_JOB_DETAIL)
    jobs = _store_call("list_mutation_jobs_for_run", job_id)
    return success_response(
        data=_scrub_value(jobs), message=f"Found {len(jobs)} mutation jobs"
    )


@router.get("/mutations/{mutation_id}")
def get_mutation_run(mutation_id: str):
    _require_valid_job_id(mutation_id)
    mjob = _store_call("get_mutation_job", mutation_id)
    if mjob is None:
        raise HTTPException(status_code=404, detail="Mutation job not found")
    return success_response(
        data=_scrub_value(mjob), message="Mutation job retrieved"
    )

"""Contracts for the v2 verification pipeline."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class GeneratedTest(BaseModel):
    name: str
    category: Literal["functional", "edge_case", "invalid", "property"]
    intent: str
    code: str


class TestSuite(BaseModel):
    target_function: str
    tests: list[GeneratedTest] = Field(min_length=1)


class TestResult(BaseModel):
    name: str
    status: Literal["pass", "fail", "crash", "timeout", "compile_error"]
    message: str = ""
    duration_ms: float | None = None


class Finding(BaseModel):
    kind: Literal["sanitizer", "static", "coverage", "mutation", "compile"]
    severity: Literal["low", "medium", "high", "critical"]
    file: str
    line: int | None
    message: str


class RunMetrics(BaseModel):
    tests_total: int
    passed: int
    failed: int
    line_coverage: float | None
    branch_coverage: float | None
    mutation_score: float | None


class VerificationRun(BaseModel):
    run_id: str
    repository_id: str
    status: Literal["queued", "running", "completed", "failed"]
    stage: str
    metrics: RunMetrics | None = None
    findings: list[Finding] = Field(default_factory=list)


class VerificationRunRequest(BaseModel):
    """Request body for ``POST /verification/runs``.

    Extra keys are accepted by the schema so the route can detect them via
    ``model_extra`` (or the raw body) and reject any attempt to smuggle source
    code, repository ids, or paths with the boundary message instead of a
    generic validation error. Only the five explicit fields are allowed.
    """

    model_config = ConfigDict(extra="allow")

    fixture: str
    function: str
    coverage: bool = True
    sanitizers: bool = True
    static: bool = True

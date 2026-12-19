"""Contracts for the v2 verification pipeline; no routes are wired yet."""

from typing import Literal

from pydantic import BaseModel, Field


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

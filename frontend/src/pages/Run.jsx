import { useState, useEffect, useCallback, useRef } from 'react'
import { useSearchParams } from 'react-router-dom'
import * as api from '../api'
import { Badge } from '../components/common/Badge'
import { Button } from '../components/common/Button'
import { Card } from '../components/common/Card'
import { InlineSpinner } from '../components/common/Spinner'
import { formatDate } from '../utils/formatters'

const PIPELINE_STAGES = [
  { key: 'generate', label: 'Generate' },
  { key: 'screen', label: 'Screen' },
  { key: 'compile', label: 'Compile' },
  { key: 'repair', label: 'Repair' },
  { key: 'execute', label: 'Execute' },
  { key: 'coverage', label: 'Coverage' },
  { key: 'sanitizers', label: 'Sanitizers' },
  { key: 'static', label: 'Static' },
]

const STAGE_BADGE = {
  pending: 'default',
  running: 'info',
  succeeded: 'success',
  failed: 'danger',
  skipped: 'warning',
}

const TEST_STATUS_BADGE = {
  pass: 'success',
  fail: 'danger',
  crash: 'danger',
  timeout: 'danger',
  compile_error: 'danger',
  rejected: 'warning',
}

function extractErrorMessage(err) {
  const detail = err?.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail) && detail[0]?.msg) return detail[0].msg
  if (err?.code === 'ERR_NETWORK' || err?.message === 'Network Error') {
    return 'Backend API is unreachable at /api/verification. Ensure FastAPI is running on port 8000.'
  }
  return err?.message || 'Request failed'
}

function triggerBlobDownload(blob, filename) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

export default function Run() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [fixtures, setFixtures] = useState([])
  const [selectedFixture, setSelectedFixture] = useState('')
  const [inventory, setInventory] = useState([])
  const [selectedFunction, setSelectedFunction] = useState('')
  const [options, setOptions] = useState({ coverage: true, sanitizers: true, static: true })

  const [recentRuns, setRecentRuns] = useState([])
  const [job, setJob] = useState(null)
  const [loadingInit, setLoadingInit] = useState(true)
  const [starting, setStarting] = useState(false)
  const [downloadingMd, setDownloadingMd] = useState(false)
  const [downloadingJson, setDownloadingJson] = useState(false)
  const [error, setError] = useState(null)
  const [expandedTests, setExpandedTests] = useState({})

  const pollTimerRef = useRef(null)
  const autorunTriggeredRef = useRef(false)

  const stopPolling = useCallback(() => {
    if (pollTimerRef.current) {
      clearInterval(pollTimerRef.current)
      pollTimerRef.current = null
    }
  }, [])

  const fetchRecentRuns = useCallback(async () => {
    try {
      const res = await api.listVerificationRuns(10)
      if (res?.success) setRecentRuns(res.data || [])
    } catch {
      // Non-fatal for recent runs switcher
    }
  }, [])

  const loadJob = useCallback(
    async (jobId) => {
      try {
        const res = await api.getVerificationRun(jobId)
        if (!res?.success || !res.data) return null
        setJob(res.data)
        if (res.data.status !== 'queued' && res.data.status !== 'running') {
          stopPolling()
          fetchRecentRuns()
        }
        return res.data
      } catch (err) {
        stopPolling()
        setError(extractErrorMessage(err))
        return null
      }
    },
    [stopPolling, fetchRecentRuns]
  )

  const startPolling = useCallback(
    (jobId) => {
      stopPolling()
      pollTimerRef.current = setInterval(() => {
        loadJob(jobId)
      }, 1000)
    },
    [stopPolling, loadJob]
  )

  useEffect(() => () => stopPolling(), [stopPolling])

  const loadInventoryForFixture = useCallback(async (fixtureName, preferredFunction = null) => {
    if (!fixtureName) return
    try {
      const res = await api.getVerificationInventory({ fixture: fixtureName })
      const funcs = res?.success ? res.data?.functions || [] : []
      setInventory(funcs)
      if (preferredFunction && funcs.some((f) => f.name === preferredFunction)) {
        setSelectedFunction(preferredFunction)
      } else if (funcs.length > 0) {
        setSelectedFunction((prev) =>
          funcs.some((f) => f.name === prev) ? prev : funcs[0].name
        )
      } else {
        setSelectedFunction('')
      }
    } catch (err) {
      setError(extractErrorMessage(err))
    }
  }, [])

  const handleStartRun = useCallback(
    async (overrideFixture = null, overrideFunction = null) => {
      const targetFixture = overrideFixture || selectedFixture
      const targetFunction = overrideFunction || selectedFunction
      if (!targetFixture || !targetFunction) return

      setStarting(true)
      setError(null)
      setExpandedTests({})
      stopPolling()

      try {
        const res = await api.startVerificationRun({
          fixture: targetFixture,
          functionName: targetFunction,
          coverage: options.coverage,
          sanitizers: options.sanitizers,
          staticAnalysis: options.static,
        })
        const jobId = res?.data?.job_id
        if (!jobId) throw new Error('Verification API did not return a job_id')

        setSearchParams({ fixture: targetFixture, function: targetFunction, job: jobId }, { replace: true })
        const initial = await loadJob(jobId)
        if (initial && (initial.status === 'queued' || initial.status === 'running')) {
          startPolling(jobId)
        }
        fetchRecentRuns()
      } catch (err) {
        setError(extractErrorMessage(err))
      } finally {
        setStarting(false)
      }
    },
    [selectedFixture, selectedFunction, options, stopPolling, loadJob, startPolling, fetchRecentRuns, setSearchParams]
  )

  useEffect(() => {
    let active = true
    async function init() {
      setLoadingInit(true)
      setError(null)
      try {
        const [fixRes, runsRes] = await Promise.all([
          api.getVerificationFixtures(),
          api.listVerificationRuns(10).catch(() => null),
        ])
        if (!active) return
        const fixList = fixRes?.success ? fixRes.data || [] : []
        setFixtures(fixList)
        if (runsRes?.success) setRecentRuns(runsRes.data || [])

        const paramFixture = searchParams.get('fixture')
        const paramFunction = searchParams.get('function')
        const paramJob = searchParams.get('job')
        const autorun = searchParams.get('autorun') === '1'

        const initialFixture =
          (paramFixture && fixList.some((f) => f.name === paramFixture) && paramFixture) ||
          (fixList.some((f) => f.name === 'string_utils') ? 'string_utils' : fixList[0]?.name || '')

        if (initialFixture) {
          setSelectedFixture(initialFixture)
          await loadInventoryForFixture(initialFixture, paramFunction)
        }

        if (paramJob) {
          const loaded = await loadJob(paramJob)
          if (loaded && (loaded.status === 'queued' || loaded.status === 'running')) {
            startPolling(paramJob)
          }
        } else if (autorun && !autorunTriggeredRef.current && initialFixture) {
          autorunTriggeredRef.current = true
          const fn = paramFunction || fixList.find((f) => f.name === initialFixture)?.functions?.[0]
          if (fn) {
            await handleStartRun(initialFixture, fn)
          }
        }
      } catch (err) {
        if (active) setError(extractErrorMessage(err))
      } finally {
        if (active) setLoadingInit(false)
      }
    }
    init()
    return () => {
      active = false
    }
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  const handleFixtureChange = async (nextFixture) => {
    setSelectedFixture(nextFixture)
    await loadInventoryForFixture(nextFixture)
  }

  const handleSelectExistingJob = async (jobId) => {
    if (!jobId) return
    setError(null)
    setExpandedTests({})
    stopPolling()
    const loaded = await loadJob(jobId)
    if (loaded) {
      setSearchParams({ fixture: loaded.fixture, function: loaded.function, job: loaded.id }, { replace: true })
      if (loaded.status === 'queued' || loaded.status === 'running') {
        startPolling(loaded.id)
      }
    }
  }

  const handleDownloadMarkdown = async () => {
    if (!job?.id) return
    setDownloadingMd(true)
    try {
      const blob = await api.downloadVerificationReportMarkdown(job.id)
      triggerBlobDownload(blob, `verification-report-${job.id}.md`)
    } catch (err) {
      setError(extractErrorMessage(err))
    } finally {
      setDownloadingMd(false)
    }
  }

  const handleDownloadJson = async () => {
    if (!job?.id) return
    setDownloadingJson(true)
    try {
      const blob = await api.downloadVerificationReportJson(job.id)
      triggerBlobDownload(blob, `verification-report-${job.id}.json`)
    } catch (err) {
      setError(extractErrorMessage(err))
    } finally {
      setDownloadingJson(false)
    }
  }

  const toggleTestRow = (name) => {
    setExpandedTests((prev) => ({ ...prev, [name]: !prev[name] }))
  }

  const selectedMeta = inventory.find((f) => f.name === selectedFunction) || null
  const result = job?.result || null
  const stagesByName = Object.fromEntries((job?.stages || []).map((s) => [s.name, s]))
  const isJobActive = job && (job.status === 'queued' || job.status === 'running')

  return (
    <div className="flex-1 overflow-y-auto px-6 py-5 space-y-4">
      <header className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-surface-700">
        <div>
          <h1 className="text-base font-semibold text-surface-100">Verification Run</h1>
          <p className="text-xs text-surface-400 mt-0.5">
            Trusted C/C++ fixture pipeline: real compile, execute, coverage, sanitizers, and static analysis.
          </p>
        </div>

        {recentRuns.length > 0 && (
          <div className="flex items-center gap-2">
            <label htmlFor="recent-run-select" className="text-xs text-surface-400">
              Load run:
            </label>
            <select
              id="recent-run-select"
              value={job?.id || ''}
              onChange={(e) => handleSelectExistingJob(e.target.value)}
              className="bg-surface-900 border border-surface-700 rounded-sm px-2.5 py-1 text-xs font-mono text-surface-200 focus:outline-none focus:border-accent-500"
            >
              <option value="">Select recent job...</option>
              {recentRuns.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.fixture}::{r.function} [{r.status}] ({r.id.slice(0, 8)})
                </option>
              ))}
            </select>
          </div>
        )}
      </header>

      {error && (
        <div className="border border-red-500/40 bg-red-500/10 rounded-sm px-3.5 py-2.5 text-xs text-red-400 flex items-center justify-between gap-3">
          <span>{error}</span>
          <button type="button" onClick={() => setError(null)} className="text-red-300 hover:text-red-100 cursor-pointer">
            Dismiss
          </button>
        </div>
      )}

      {/* Target Picker */}
      <Card padding={false} className="p-3.5 space-y-3">
        {loadingInit ? (
          <InlineSpinner text="Loading trusted fixtures..." />
        ) : (
          <div className="flex flex-wrap items-end gap-3">
            <div className="min-w-[160px]">
              <label htmlFor="fixture-select" className="block text-[11px] font-medium text-surface-400 uppercase tracking-wider mb-1">
                Fixture
              </label>
              <select
                id="fixture-select"
                value={selectedFixture}
                onChange={(e) => handleFixtureChange(e.target.value)}
                disabled={starting || isJobActive}
                className="w-full bg-surface-950 border border-surface-700 rounded-sm px-2.5 py-1.5 text-xs font-mono text-surface-100 focus:outline-none focus:border-accent-500"
              >
                {fixtures.map((f) => (
                  <option key={f.name} value={f.name}>
                    {f.name} ({f.functions.length} fn)
                  </option>
                ))}
              </select>
            </div>

            <div className="min-w-[200px] flex-1 max-w-xs">
              <label htmlFor="function-select" className="block text-[11px] font-medium text-surface-400 uppercase tracking-wider mb-1">
                Function
              </label>
              <select
                id="function-select"
                value={selectedFunction}
                onChange={(e) => setSelectedFunction(e.target.value)}
                disabled={starting || isJobActive || inventory.length === 0}
                className="w-full bg-surface-950 border border-surface-700 rounded-sm px-2.5 py-1.5 text-xs font-mono text-surface-100 focus:outline-none focus:border-accent-500"
              >
                {inventory.map((fn) => (
                  <option key={fn.name} value={fn.name}>
                    {fn.name} (L{fn.line})
                  </option>
                ))}
              </select>
            </div>

            <div className="flex items-center gap-4 py-1.5 px-2 border border-surface-700 bg-surface-950 rounded-sm">
              {[
                { key: 'coverage', label: 'Coverage' },
                { key: 'sanitizers', label: 'Sanitizers' },
                { key: 'static', label: 'Static' },
              ].map((opt) => (
                <label key={opt.key} className="flex items-center gap-1.5 text-xs text-surface-300 cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={options[opt.key]}
                    disabled={starting || isJobActive}
                    onChange={(e) => setOptions((prev) => ({ ...prev, [opt.key]: e.target.checked }))}
                    className="accent-accent-500"
                  />
                  {opt.label}
                </label>
              ))}
            </div>

            <Button
              variant="primary"
              size="sm"
              loading={starting || isJobActive}
              disabled={!selectedFixture || !selectedFunction}
              onClick={() => handleStartRun()}
            >
              {isJobActive ? `Running (${job.stage})` : 'Run Verification'}
            </Button>
          </div>
        )}

        {selectedMeta && (
          <div className="pt-2 border-t border-surface-800 flex flex-wrap items-center justify-between gap-2 text-xs">
            <code className="text-surface-200 font-mono text-[12px]">{selectedMeta.signature}</code>
            <div className="flex items-center gap-2">
              <span className="font-mono text-surface-500">
                {selectedMeta.file}:{selectedMeta.line}
              </span>
              {selectedMeta.risk_flags?.map((flag) => (
                <Badge key={flag} variant="default">
                  {flag}
                </Badge>
              ))}
            </div>
          </div>
        )}
      </Card>

      {/* Pipeline Stages */}
      <Card padding={false} className="p-3.5">
        <div className="flex items-center justify-between mb-2.5">
          <div className="flex items-center gap-2">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-surface-300">Pipeline</h2>
            {job && (
              <span className="text-xs font-mono text-surface-500">
                {job.id.slice(0, 8)} · {job.fixture}::{job.function}
              </span>
            )}
          </div>
          {job && (
            <Badge
              variant={
                job.status === 'succeeded'
                  ? 'success'
                  : job.status === 'failed'
                  ? 'danger'
                  : 'info'
              }
            >
              {job.status}
            </Badge>
          )}
        </div>

        <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-8 gap-2">
          {PIPELINE_STAGES.map((stageDef, idx) => {
            const st = stagesByName[stageDef.key]
            const status = st?.status || 'pending'
            const isCurrent = isJobActive && job?.stage === stageDef.key
            return (
              <div
                key={stageDef.key}
                className={`border rounded-sm p-2 bg-surface-950 ${
                  isCurrent
                    ? 'border-sky-500/60'
                    : status === 'succeeded'
                    ? 'border-accent-500/40'
                    : status === 'failed'
                    ? 'border-red-500/40'
                    : 'border-surface-700'
                }`}
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="text-[11px] font-mono text-surface-400">
                    {idx + 1}. {stageDef.label}
                  </span>
                </div>
                <div className="mt-1.5 flex items-center justify-between">
                  <Badge variant={STAGE_BADGE[status] || 'default'}>{status}</Badge>
                </div>
                {st?.detail && (
                  <p className="mt-1.5 text-[11px] font-mono text-surface-400 truncate" title={st.detail}>
                    {st.detail}
                  </p>
                )}
              </div>
            )
          })}
        </div>
      </Card>

      {/* Pre-run empty state */}
      {!job && !loadingInit && (
        <Card className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-xs font-semibold uppercase tracking-wider text-surface-200">
                Ready to Verify
              </h2>
              <p className="text-xs text-surface-400 mt-1">
                Select a trusted C++ fixture and function above, then click <span className="text-surface-200 font-medium">Run Verification</span> to execute the 8-stage pipeline.
              </p>
            </div>
            <Button
              variant="primary"
              size="xs"
              disabled={!selectedFixture || !selectedFunction}
              loading={starting}
              onClick={() => handleStartRun()}
            >
              Run {selectedFixture && selectedFunction ? `${selectedFixture}::${selectedFunction}` : 'Verification'}
            </Button>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5 pt-2 border-t border-surface-800 text-xs">
            <div className="border border-surface-700 bg-surface-950 rounded-sm p-2.5">
              <div className="font-mono text-[11px] text-accent-400">1. Generate &amp; Screen</div>
              <p className="text-surface-400 mt-1">Generates C++17 unit tests and screens out unsafe/invalid code before compilation.</p>
            </div>
            <div className="border border-surface-700 bg-surface-950 rounded-sm p-2.5">
              <div className="font-mono text-[11px] text-accent-400">2. Compile, Repair &amp; Execute</div>
              <p className="text-surface-400 mt-1">Compiles with g++, runs repair rounds on compile errors, and executes binaries.</p>
            </div>
            <div className="border border-surface-700 bg-surface-950 rounded-sm p-2.5">
              <div className="font-mono text-[11px] text-accent-400">3. Coverage &amp; Sanitizers</div>
              <p className="text-surface-400 mt-1">Collects gcov line/branch percentages and runs ASan/UBSan + cppcheck static analysis.</p>
            </div>
            <div className="border border-surface-700 bg-surface-950 rounded-sm p-2.5">
              <div className="font-mono text-[11px] text-accent-400">4. Verdict &amp; Report</div>
              <p className="text-surface-400 mt-1">Produces a pass/fail verdict banner, expandable test rows, and Markdown/JSON export.</p>
            </div>
          </div>
        </Card>
      )}

      {/* Job-level error if failed before producing result */}
      {job?.status === 'failed' && job?.error && (
        <div className="border border-red-500/40 bg-red-500/10 rounded-sm p-3.5 text-xs text-red-300 font-mono">
          <div className="font-semibold text-red-400 mb-1">Job Failed</div>
          <pre className="whitespace-pre-wrap break-words">{job.error}</pre>
        </div>
      )}

      {/* Verdict Banner + Metrics */}
      {result && (
        <div
          className={`border rounded-sm p-4 space-y-3 ${
            result.verdict === 'passed'
              ? 'border-accent-500/50 bg-accent-500/5'
              : 'border-red-500/50 bg-red-500/5'
          }`}
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="flex items-center gap-2.5">
                <Badge variant={result.verdict === 'passed' ? 'success' : 'danger'}>
                  {result.verdict?.toUpperCase()}
                </Badge>
                <span className="text-sm font-semibold text-surface-100">{result.verdict_summary}</span>
              </div>
              <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-xs font-mono text-surface-400">
                <span>Model: {result.model || 'unknown'}</span>
                <span>Completed: {formatDate(result.completed_at)}</span>
                <span>
                  Compile (pre/post repair): {result.summary?.compile_success_before_repair ?? 0}/
                  {result.summary?.compile_success_after_repair ?? 0}
                </span>
              </div>
            </div>

            <div className="flex items-center gap-2">
              <Button variant="secondary" size="xs" loading={downloadingMd} onClick={handleDownloadMarkdown}>
                Download Markdown
              </Button>
              <Button variant="ghost" size="xs" loading={downloadingJson} onClick={handleDownloadJson}>
                JSON
              </Button>
            </div>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 pt-2 border-t border-surface-700/70">
            <div className="bg-surface-950 border border-surface-700 rounded-sm px-3 py-2">
              <div className="text-[11px] text-surface-400">Executed / Passed</div>
              <div className="text-sm font-mono font-semibold text-surface-100 mt-0.5">
                {result.summary?.passed ?? 0} / {result.summary?.tests_executed ?? 0}
              </div>
            </div>
            <div className="bg-surface-950 border border-surface-700 rounded-sm px-3 py-2">
              <div className="text-[11px] text-surface-400">Line Coverage</div>
              <div className="text-sm font-mono font-semibold text-surface-100 mt-0.5">
                {result.coverage?.line_coverage_pct != null
                  ? `${Number(result.coverage.line_coverage_pct).toFixed(1)}%`
                  : result.coverage?.status || 'unavailable'}
              </div>
            </div>
            <div className="bg-surface-950 border border-surface-700 rounded-sm px-3 py-2">
              <div className="text-[11px] text-surface-400">Branch Coverage</div>
              <div className="text-sm font-mono font-semibold text-surface-100 mt-0.5">
                {result.coverage?.branch_coverage_pct != null
                  ? `${Number(result.coverage.branch_coverage_pct).toFixed(1)}%`
                  : result.coverage?.status || 'unavailable'}
              </div>
            </div>
            <div className="bg-surface-950 border border-surface-700 rounded-sm px-3 py-2">
              <div className="text-[11px] text-surface-400">Sanitizer Findings</div>
              <div className="text-sm font-mono font-semibold text-surface-100 mt-0.5">
                {result.sanitizers?.findings?.length ?? 0} ({result.sanitizers?.status || 'skipped'})
              </div>
            </div>
            <div className="bg-surface-950 border border-surface-700 rounded-sm px-3 py-2">
              <div className="text-[11px] text-surface-400">Static Findings</div>
              <div className="text-sm font-mono font-semibold text-surface-100 mt-0.5">
                {result.static?.findings?.length ?? 0} ({result.static?.status || 'skipped'})
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Generated Tests Table (expandable rows) */}
      {result && (
        <Card padding={false}>
          <div className="px-4 py-2.5 border-b border-surface-700 flex items-center justify-between">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-surface-300">
              Generated Tests ({result.tests?.length ?? 0})
            </h2>
            {result.rejected?.length > 0 && (
              <span className="text-xs font-mono text-amber-400">
                {result.rejected.length} rejected by screen
              </span>
            )}
          </div>

          {!result.tests || result.tests.length === 0 ? (
            <div className="p-4 text-xs text-surface-400">No tests recorded for this run.</div>
          ) : (
            <div className="divide-y divide-surface-800">
              {result.tests.map((test) => {
                const isOpen = !!expandedTests[test.name]
                return (
                  <div key={test.name} className="text-xs">
                    <button
                      type="button"
                      onClick={() => toggleTestRow(test.name)}
                      className="w-full px-4 py-2 flex items-center justify-between gap-3 text-left hover:bg-surface-800/50 transition-colors cursor-pointer"
                    >
                      <div className="flex items-center gap-2.5 min-w-0">
                        <Badge variant={TEST_STATUS_BADGE[test.status] || 'default'}>{test.status}</Badge>
                        <span className="font-mono text-surface-100 truncate">{test.name}</span>
                        <span className="font-mono text-[11px] text-surface-500">{test.category}</span>
                      </div>
                      <div className="flex items-center gap-3 shrink-0 font-mono text-[11px] text-surface-400">
                        {test.repair_rounds > 0 && <span>repairs: {test.repair_rounds}</span>}
                        <span>{isOpen ? 'Hide' : 'Inspect'}</span>
                      </div>
                    </button>

                    {isOpen && (
                      <div className="px-4 py-3 bg-surface-950 border-t border-surface-800 space-y-2">
                        <div>
                          <span className="text-[11px] uppercase tracking-wider text-surface-500">Intent: </span>
                          <span className="text-surface-200">{test.intent || 'Not provided'}</span>
                        </div>
                        {test.message && (
                          <div>
                            <div className="text-[11px] uppercase tracking-wider text-surface-500 mb-1">
                              Output / Failure
                            </div>
                            <pre className="p-2.5 bg-surface-900 border border-surface-700 rounded-sm font-mono text-[11px] text-surface-200 whitespace-pre-wrap break-words">
                              {test.message}
                            </pre>
                          </div>
                        )}
                        <div className="text-[11px] font-mono text-surface-500">
                          Generated C++ test source code is not included in the Phase B `/verification/runs/{'{job_id}'}` payload.
                        </div>
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          )}
        </Card>
      )}

      {/* Findings & Coverage Details */}
      {result && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <Card padding={false}>
            <div className="px-4 py-2.5 border-b border-surface-700 flex items-center justify-between">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-surface-300">
                Sanitizer & Static Findings ({result.findings?.length ?? 0})
              </h2>
            </div>
            {!result.findings || result.findings.length === 0 ? (
              <div className="p-4 text-xs text-surface-400">No sanitizer or static analysis findings.</div>
            ) : (
              <div className="divide-y divide-surface-800">
                {result.findings.map((finding, idx) => (
                  <div key={`${finding.kind}-${idx}`} className="px-4 py-2.5 text-xs space-y-1">
                    <div className="flex items-center gap-2">
                      <Badge variant={finding.severity === 'critical' || finding.severity === 'high' ? 'danger' : 'warning'}>
                        {finding.kind}:{finding.severity}
                      </Badge>
                      <span className="font-mono text-surface-300">
                        {finding.file}
                        {finding.line != null ? `:${finding.line}` : ''}
                      </span>
                    </div>
                    <p className="text-surface-200 font-mono text-[11px] break-words">{finding.message}</p>
                  </div>
                ))}
              </div>
            )}
          </Card>

          <Card padding={false}>
            <div className="px-4 py-2.5 border-b border-surface-700">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-surface-300">
                Coverage & Screening Detail
              </h2>
            </div>
            <div className="p-4 space-y-2.5 text-xs">
              <div>
                <span className="text-surface-400">Coverage detail: </span>
                <span className="font-mono text-surface-200">{result.coverage?.detail || 'none'}</span>
              </div>
              {result.coverage?.uncovered_lines?.length > 0 && (
                <div>
                  <span className="text-surface-400">Uncovered lines: </span>
                  <span className="font-mono text-surface-200">
                    {result.coverage.uncovered_lines.join(', ')}
                  </span>
                </div>
              )}
              {result.rejected?.length > 0 && (
                <div className="pt-2 border-t border-surface-800 space-y-1">
                  <div className="text-surface-400">Rejected tests:</div>
                  {result.rejected.map((r) => (
                    <div key={r.name} className="font-mono text-[11px] text-amber-300">
                      {r.name}: {r.reason}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </Card>
        </div>
      )}
    </div>
  )
}

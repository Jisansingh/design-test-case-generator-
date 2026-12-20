import { useEffect, useState, useCallback } from 'react'
import { useNavigate } from 'react-router-dom'
import * as api from '../api'
import { Badge } from '../components/common/Badge'
import { Button } from '../components/common/Button'
import { Card } from '../components/common/Card'
import { EmptyState } from '../components/common/EmptyState'
import { PageSpinner } from '../components/common/Spinner'
import { formatDate } from '../utils/formatters'

function formatApiError(err) {
  const detail = err?.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (err?.code === 'ERR_NETWORK' || err?.message === 'Network Error') {
    return 'Cannot reach the verification API at /api/verification/runs. Ensure the FastAPI server is running on port 8000.'
  }
  return err?.message || 'Failed to load verification runs'
}

export default function Dashboard() {
  const navigate = useNavigate()
  const [runs, setRuns] = useState([])
  const [fixtures, setFixtures] = useState([])
  const [detailsById, setDetailsById] = useState({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  const loadDashboard = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [runsRes, fixRes] = await Promise.all([
        api.listVerificationRuns(15),
        api.getVerificationFixtures().catch(() => null),
      ])
      const list = runsRes?.success ? runsRes.data || [] : []
      setRuns(list)
      setFixtures(fixRes?.success ? fixRes.data || [] : [])

      const succeeded = list.filter((r) => r.status === 'succeeded').slice(0, 6)
      if (succeeded.length > 0) {
        const settled = await Promise.allSettled(
          succeeded.map((r) => api.getVerificationRun(r.id))
        )
        const map = {}
        for (const item of settled) {
          if (item.status === 'fulfilled' && item.value?.success && item.value.data) {
            const job = item.value.data
            map[job.id] = job
          }
        }
        setDetailsById(map)
      } else {
        setDetailsById({})
      }
    } catch (err) {
      setError(formatApiError(err))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    loadDashboard()
  }, [loadDashboard])

  const runStringUtilsFixture = () => {
    navigate('/run?fixture=string_utils&function=trim&autorun=1')
  }

  if (loading) return <PageSpinner />

  const latestSucceeded = runs.find((r) => r.status === 'succeeded' && detailsById[r.id]?.result)
  const latestResult = latestSucceeded ? detailsById[latestSucceeded.id].result : null

  return (
    <div className="flex-1 overflow-y-auto px-6 py-5 space-y-5">
      <header className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-surface-700">
        <div>
          <h1 className="text-base font-semibold text-surface-100">Verification Console</h1>
          <p className="text-xs text-surface-400 mt-0.5">
            Real C/C++ test generation, compilation, execution, coverage, sanitizers, and static analysis.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="secondary" size="xs" onClick={() => navigate('/inventory')}>
            Function Inventory
          </Button>
          <Button variant="primary" size="xs" onClick={() => navigate('/run')}>
            New Run
          </Button>
        </div>
      </header>

      {error && (
        <div className="border border-red-500/40 bg-red-500/10 rounded-sm p-4 flex flex-wrap items-center justify-between gap-3">
          <div className="text-xs text-red-300">
            <div className="font-semibold text-red-400">Backend Connection Unavailable</div>
            <p className="mt-1">{error}</p>
          </div>
          <Button variant="secondary" size="xs" onClick={loadDashboard}>
            Retry
          </Button>
        </div>
      )}

      {!error && latestResult && (
        <div
          className={`border rounded-sm p-4 flex flex-wrap items-center justify-between gap-4 ${
            latestResult.verdict === 'passed'
              ? 'border-accent-500/50 bg-accent-500/5'
              : 'border-red-500/50 bg-red-500/5'
          }`}
        >
          <div className="space-y-1 min-w-0">
            <div className="flex items-center gap-2">
              <span className="text-[11px] font-mono uppercase tracking-wider text-surface-400">
                Latest Verdict
              </span>
              <Badge variant={latestResult.verdict === 'passed' ? 'success' : 'danger'}>
                {latestResult.verdict?.toUpperCase()}
              </Badge>
              <span className="text-xs font-mono text-surface-200">
                {latestResult.fixture}::{latestResult.function}
              </span>
            </div>
            <p className="text-sm font-medium text-surface-100">{latestResult.verdict_summary}</p>
            <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs font-mono text-surface-400">
              <span>
                Passed: {latestResult.summary?.passed ?? 0}/{latestResult.summary?.tests_executed ?? 0}
              </span>
              <span>
                Line Cov:{' '}
                {latestResult.coverage?.line_coverage_pct != null
                  ? `${Number(latestResult.coverage.line_coverage_pct).toFixed(1)}%`
                  : latestResult.coverage?.status || 'unavailable'}
              </span>
              <span>Findings: {latestResult.findings?.length ?? 0}</span>
            </div>
          </div>
          <Button
            variant="secondary"
            size="xs"
            onClick={() => navigate(`/run?job=${encodeURIComponent(latestSucceeded.id)}`)}
          >
            Inspect Run
          </Button>
        </div>
      )}

      {!error && runs.length === 0 ? (
        <EmptyState
          title="No verification runs recorded yet"
          description="Run the trusted string_utils C++ fixture (trim) to generate tests, compile with g++, collect gcov coverage, and produce a real verification verdict."
          action={
            <Button variant="primary" size="sm" onClick={runStringUtilsFixture}>
              Run the string_utils fixture
            </Button>
          }
        />
      ) : (
        <Card padding={false}>
          <div className="px-4 py-2.5 border-b border-surface-700 flex items-center justify-between">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-surface-300">
              Recent Verification Runs ({runs.length})
            </h2>
            <Button variant="secondary" size="xs" onClick={loadDashboard}>
              Refresh
            </Button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-surface-700 bg-surface-950 text-[11px] uppercase tracking-wider text-surface-400">
                  <th className="py-2 px-3 font-medium">Run ID</th>
                  <th className="py-2 px-3 font-medium">Target</th>
                  <th className="py-2 px-3 font-medium">Status</th>
                  <th className="py-2 px-3 font-medium">Verdict</th>
                  <th className="py-2 px-3 font-medium">Line Coverage</th>
                  <th className="py-2 px-3 font-medium">Created</th>
                  <th className="py-2 px-3 font-medium text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-surface-800">
                {runs.map((r) => {
                  const detail = detailsById[r.id]?.result
                  const cov = detail?.coverage?.line_coverage_pct
                  return (
                    <tr key={r.id} className="hover:bg-surface-800/40">
                      <td className="py-2 px-3 font-mono text-surface-300 whitespace-nowrap">
                        {r.id.slice(0, 8)}
                      </td>
                      <td className="py-2 px-3 font-mono text-surface-100 whitespace-nowrap">
                        {r.fixture}::{r.function}
                      </td>
                      <td className="py-2 px-3 whitespace-nowrap">
                        <Badge
                          variant={
                            r.status === 'succeeded'
                              ? 'success'
                              : r.status === 'failed'
                              ? 'danger'
                              : 'info'
                          }
                        >
                          {r.status}
                        </Badge>
                      </td>
                      <td className="py-2 px-3 whitespace-nowrap">
                        {detail?.verdict ? (
                          <Badge variant={detail.verdict === 'passed' ? 'success' : 'danger'}>
                            {detail.verdict}
                          </Badge>
                        ) : (
                          <span className="font-mono text-surface-500">{r.stage}</span>
                        )}
                      </td>
                      <td className="py-2 px-3 font-mono text-surface-300 whitespace-nowrap">
                        {cov != null ? `${Number(cov).toFixed(1)}%` : '—'}
                      </td>
                      <td className="py-2 px-3 font-mono text-surface-400 whitespace-nowrap">
                        {formatDate(r.created_at)}
                      </td>
                      <td className="py-2 px-3 text-right whitespace-nowrap">
                        <Button
                          variant="secondary"
                          size="xs"
                          onClick={() => navigate(`/run?job=${encodeURIComponent(r.id)}`)}
                        >
                          Open
                        </Button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {!error && fixtures.length > 0 && (
        <Card padding={false}>
          <div className="px-4 py-2.5 border-b border-surface-700 flex items-center justify-between">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-surface-300">
              Trusted Fixtures (Executable)
            </h2>
            <Button variant="secondary" size="xs" onClick={() => navigate('/inventory')}>
              Browse All Functions
            </Button>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 divide-y md:divide-y-0 md:divide-x divide-surface-800">
            {fixtures.map((f) => (
              <div key={f.name} className="p-3.5 flex items-center justify-between gap-3">
                <div className="min-w-0">
                  <div className="text-xs font-mono font-semibold text-surface-100">{f.name}</div>
                  <div className="text-[11px] font-mono text-surface-400 truncate mt-0.5">
                    {f.functions.length} functions: {f.functions.slice(0, 4).join(', ')}
                    {f.functions.length > 4 ? ', ...' : ''}
                  </div>
                </div>
                <Button
                  variant="primary"
                  size="xs"
                  onClick={() =>
                    navigate(
                      `/run?fixture=${encodeURIComponent(f.name)}&function=${encodeURIComponent(f.functions[0] || '')}&autorun=1`
                    )
                  }
                >
                  Run {f.functions[0] || f.name}
                </Button>
              </div>
            ))}
          </div>
        </Card>
      )}
    </div>
  )
}

import { useState, useEffect, useCallback } from 'react'
import { useNavigate } from 'react-router-dom'
import * as api from '../api'
import { Badge } from '../components/common/Badge'
import { Button } from '../components/common/Button'
import { PageSpinner } from '../components/common/Spinner'
import { formatDate } from '../utils/formatters'

function extractError(err) {
  const detail = err?.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (err?.code === 'ERR_NETWORK' || err?.message === 'Network Error') {
    return 'Backend API is unreachable. Ensure FastAPI is running on port 8000.'
  }
  return err?.message || 'Failed to load function inventory'
}

export default function Inventory() {
  const navigate = useNavigate()
  const [fixtures, setFixtures] = useState([])
  const [repos, setRepos] = useState([])
  const [sourceKey, setSourceKey] = useState('')
  const [inventory, setInventory] = useState([])
  const [truncated, setTruncated] = useState(false)
  const [latestRunsByTarget, setLatestRunsByTarget] = useState({})
  const [coverageByRunId, setCoverageByRunId] = useState({})
  const [loading, setLoading] = useState(true)
  const [loadingTable, setLoadingTable] = useState(false)
  const [error, setError] = useState(null)

  const loadTargetInventory = useCallback(async (key) => {
    if (!key) return
    setLoadingTable(true)
    setError(null)
    try {
      const [kind, id] = key.split(':')
      const res =
        kind === 'fixture'
          ? await api.getVerificationInventory({ fixture: id })
          : await api.getVerificationInventory({ repositoryId: id })
      if (res?.success) {
        setInventory(res.data?.functions || [])
        setTruncated(!!res.data?.truncated)
      } else {
        setError(res?.error?.message || 'Failed to load inventory')
      }
    } catch (err) {
      setError(extractError(err))
    } finally {
      setLoadingTable(false)
    }
  }, [])

  useEffect(() => {
    let active = true
    async function init() {
      setLoading(true)
      setError(null)
      try {
        const [fixRes, repoRes, runsRes] = await Promise.all([
          api.getVerificationFixtures(),
          api.getRepositories().catch(() => null),
          api.listVerificationRuns(50).catch(() => null),
        ])
        if (!active) return

        const fixList = fixRes?.success ? fixRes.data || [] : []
        const repoList = repoRes?.success ? repoRes.data || [] : []
        setFixtures(fixList)
        setRepos(repoList)

        const runs = runsRes?.success ? runsRes.data || [] : []
        const runMap = {}
        for (const r of runs) {
          const target = `${r.fixture}:${r.function}`
          if (!runMap[target]) {
            runMap[target] = r
          }
        }
        setLatestRunsByTarget(runMap)

        const succeededLatest = Object.values(runMap).filter((r) => r.status === 'succeeded')
        if (succeededLatest.length > 0) {
          const settled = await Promise.allSettled(
            succeededLatest.map((r) => api.getVerificationRun(r.id))
          )
          if (!active) return
          const covMap = {}
          for (const item of settled) {
            if (item.status === 'fulfilled' && item.value?.success && item.value.data) {
              const job = item.value.data
              covMap[job.id] = job.result?.coverage?.line_coverage_pct ?? null
            }
          }
          setCoverageByRunId(covMap)
        }

        const defaultKey = fixList[0]
          ? `fixture:${fixList[0].name}`
          : repoList[0]
          ? `repo:${repoList[0].repository_id}`
          : ''
        setSourceKey(defaultKey)
        if (defaultKey) {
          await loadTargetInventory(defaultKey)
        }
      } catch (err) {
        if (active) setError(extractError(err))
      } finally {
        if (active) setLoading(false)
      }
    }
    init()
    return () => {
      active = false
    }
  }, [loadTargetInventory])

  if (loading) return <PageSpinner />

  const [sourceKind, sourceId] = sourceKey.split(':')
  const isFixture = sourceKind === 'fixture'

  return (
    <div className="flex-1 overflow-y-auto px-6 py-5 space-y-4">
      <header className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-surface-700">
        <div>
          <h1 className="text-base font-semibold text-surface-100">Function Inventory</h1>
          <p className="text-xs text-surface-400 mt-0.5">
            Static C/C++ function inventory from `/verification/inventory`. Trusted fixtures can be run directly; uploaded repositories are inventory-only.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <select
            value={sourceKey}
            onChange={(e) => {
              setSourceKey(e.target.value)
              loadTargetInventory(e.target.value)
            }}
            className="bg-surface-900 border border-surface-700 rounded-sm px-2.5 py-1.5 text-xs font-mono text-surface-100 focus:outline-none focus:border-accent-500"
          >
            {fixtures.length > 0 && (
              <optgroup label="Trusted Fixtures (Executable)">
                {fixtures.map((f) => (
                  <option key={`fixture:${f.name}`} value={`fixture:${f.name}`}>
                    fixture: {f.name}
                  </option>
                ))}
              </optgroup>
            )}
            {repos.length > 0 && (
              <optgroup label="Uploaded Repositories (Inventory Only)">
                {repos.map((r) => (
                  <option key={`repo:${r.repository_id}`} value={`repo:${r.repository_id}`}>
                    repo: {r.repository_name}
                  </option>
                ))}
              </optgroup>
            )}
          </select>
          <Button variant="secondary" size="xs" onClick={() => loadTargetInventory(sourceKey)}>
            Refresh
          </Button>
        </div>
      </header>

      {error && (
        <div className="border border-red-500/40 bg-red-500/10 rounded-sm px-3.5 py-2.5 text-xs text-red-400 flex items-center justify-between">
          <span>{error}</span>
          <Button variant="secondary" size="xs" onClick={() => loadTargetInventory(sourceKey)}>
            Retry
          </Button>
        </div>
      )}

      {truncated && (
        <div className="border border-amber-500/40 bg-amber-500/10 rounded-sm px-3.5 py-2 text-xs text-amber-300">
          Inventory output was truncated at backend safety caps (200 files / 500 functions / 4 MiB).
        </div>
      )}

      <div className="border border-surface-700 bg-surface-900 rounded-sm overflow-hidden">
        <table className="w-full table-fixed text-left border-collapse text-xs">
          <thead>
            <tr className="border-b border-surface-700 bg-surface-950 text-[11px] uppercase tracking-wider text-surface-400">
              <th className="py-2 px-3 font-medium w-[24%]">Function</th>
              <th className="py-2 px-3 font-medium w-[20%]">File</th>
              <th className="py-2 px-3 font-medium w-[22%]">Risk Flags</th>
              <th className="py-2 px-3 font-medium w-[13%]">Last Run</th>
              <th className="py-2 px-3 font-medium w-[8%]">Coverage</th>
              <th className="py-2 px-3 font-medium w-[7%]">Status</th>
              <th className="py-2 px-3 font-medium w-[6%] text-right">Action</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-surface-800">
            {loadingTable ? (
              <tr>
                <td colSpan={7} className="py-6 px-3 text-center text-surface-400 font-mono">
                  Loading inventory...
                </td>
              </tr>
            ) : inventory.length === 0 ? (
              <tr>
                <td colSpan={7} className="py-6 px-3 text-center text-surface-400">
                  No C/C++ functions found in this target.
                </td>
              </tr>
            ) : (
              inventory.map((fn) => {
                const run = isFixture ? latestRunsByTarget[`${sourceId}:${fn.name}`] : null
                const cov = run ? coverageByRunId[run.id] : null
                return (
                  <tr key={`${fn.file}:${fn.line}:${fn.name}`} className="hover:bg-surface-800/40 align-top">
                    <td className="py-2 px-3 font-mono text-surface-100">
                      <div className="truncate font-medium" title={fn.name}>
                        {fn.name}
                      </div>
                      <div className="text-[11px] text-surface-500 truncate" title={fn.signature}>
                        {fn.signature}
                      </div>
                    </td>
                    <td className="py-2 px-3 font-mono text-surface-300">
                      <div className="truncate" title={`${fn.file}:${fn.line}`}>
                        {fn.file}:{fn.line}
                      </div>
                    </td>
                    <td className="py-2 px-3">
                      <div className="flex flex-wrap gap-1">
                        {fn.risk_flags?.length > 0 ? (
                          fn.risk_flags.map((flag) => (
                            <Badge key={flag} variant="default">
                              {flag}
                            </Badge>
                          ))
                        ) : (
                          <span className="text-surface-500 font-mono">none</span>
                        )}
                      </div>
                    </td>
                    <td className="py-2 px-3 font-mono text-surface-400 truncate">
                      {run ? formatDate(run.created_at) : '—'}
                    </td>
                    <td className="py-2 px-3 font-mono text-surface-300 whitespace-nowrap">
                      {run && cov != null ? (
                        <button
                          type="button"
                          onClick={() => navigate(`/run?job=${encodeURIComponent(run.id)}`)}
                          className="text-accent-400 hover:underline cursor-pointer"
                        >
                          {Number(cov).toFixed(1)}%
                        </button>
                      ) : run ? (
                        <button
                          type="button"
                          onClick={() => navigate(`/run?job=${encodeURIComponent(run.id)}`)}
                          className="text-surface-400 hover:text-surface-200 hover:underline cursor-pointer"
                        >
                          —
                        </button>
                      ) : (
                        '—'
                      )}
                    </td>
                    <td className="py-2 px-3 whitespace-nowrap">
                      {run ? (
                        <Badge
                          variant={
                            run.status === 'succeeded'
                              ? 'success'
                              : run.status === 'failed'
                              ? 'danger'
                              : 'info'
                          }
                        >
                          {run.status}
                        </Badge>
                      ) : (
                        <span className="text-surface-500 font-mono">
                          {isFixture ? 'not run' : 'inv-only'}
                        </span>
                      )}
                    </td>
                    <td className="py-2 px-3 text-right whitespace-nowrap">
                      {isFixture ? (
                        <Button
                          variant="primary"
                          size="xs"
                          onClick={() =>
                            navigate(
                              `/run?fixture=${encodeURIComponent(sourceId)}&function=${encodeURIComponent(fn.name)}&autorun=1`
                            )
                          }
                        >
                          Run
                        </Button>
                      ) : (
                        <span className="text-[11px] font-mono text-surface-500">Locked</span>
                      )}
                    </td>
                  </tr>
                )
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}

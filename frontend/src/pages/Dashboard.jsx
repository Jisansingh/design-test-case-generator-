import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { getProjects, getReports } from '../api'
import { Spinner } from '../components/common/Spinner'
import { Button } from '../components/common/Button'
import { formatDate, statusLabel } from '../utils/formatters'

export default function Dashboard() {
  const navigate = useNavigate()
  const [projects, setProjects] = useState([])
  const [reports, setReports] = useState([])
  const [loading, setLoading] = useState(true)
  const [stats, setStats] = useState({ total: 0, tests: 0, passed: 0, reports: 0 })

  useEffect(() => {
    Promise.all([getProjects(), getReports()]).then(([pRes, rRes]) => {
      const pList = pRes.success ? (pRes.data || []) : []
      const rList = rRes.success ? (rRes.data || []) : []
      setProjects(pList)
      setReports(rList)
      setStats({
        total: pList.length,
        tests: pList.reduce((s, p) => s + (p.generated_tests || 0), 0),
        passed: pList.reduce((s, p) => s + (p.passed || 0), 0),
        reports: rList.length,
      })
    }).catch(() => {}).finally(() => setLoading(false))
  }, [])

  if (loading) return <div className="flex-1 flex items-center justify-center"><Spinner size="lg" /></div>

  const recentProjects = projects.slice(-4).reverse()
  const recentReports = reports.slice(-4).reverse()
  const metrics = [
    { label: 'Projects', value: stats.total },
    { label: 'Tests generated', value: stats.tests },
    { label: 'Tests passed', value: stats.passed },
    { label: 'Reports', value: stats.reports },
  ]

  return (
    <div className="flex-1 overflow-y-auto px-8 py-8">
      <header className="flex flex-wrap items-end justify-between gap-5 pb-7">
        <div className="max-w-2xl">
          <h1 className="text-2xl font-semibold text-surface-100">Generate and run software tests</h1>
          <p className="text-sm text-surface-500 mt-2">
            Describe a feature or open a repository to generate tests, execute them, and review the results.
          </p>
        </div>
        <Button size="md" onClick={() => navigate('/workspace')}>Open workspace</Button>
      </header>

      <section aria-label="Workspace totals" className="grid grid-cols-2 md:grid-cols-4 gap-6 border-y border-surface-700 py-5">
        {metrics.map(({ label, value }) => (
          <div key={label}>
            <p className="text-sm text-surface-500">{label}</p>
            <p className="text-2xl font-semibold text-surface-100 mt-1">{value}</p>
          </div>
        ))}
      </section>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-10 pt-8">
        <section>
          <header className="flex items-center justify-between border-b border-surface-700 pb-3 mb-1">
            <h2 className="text-base font-semibold text-surface-100">Recent projects</h2>
            <Button variant="ghost" size="xs" onClick={() => navigate('/projects')}>All projects</Button>
          </header>
          {recentProjects.length === 0 ? (
            <p className="text-sm text-surface-500 py-4">No projects yet.</p>
          ) : (
            <ul className="divide-y divide-surface-800">
              {recentProjects.map((p, i) => (
                <li key={p.project_name || p.created_at || i}>
                  <button
                    type="button"
                    onClick={() => navigate(`/projects/${encodeURIComponent(p.project_name)}`)}
                    className="w-full flex items-center justify-between gap-4 py-3 text-left hover:text-accent-600 transition-colors"
                  >
                    <span className="min-w-0">
                      <span className="block text-sm font-medium text-surface-200 truncate">{p.project_name}</span>
                      <span className="block text-xs text-surface-500 mt-1">{formatDate(p.created_at)}</span>
                    </span>
                    <span className="shrink-0 text-xs text-surface-500">{statusLabel(p.status)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section>
          <header className="flex items-center justify-between border-b border-surface-700 pb-3 mb-1">
            <h2 className="text-base font-semibold text-surface-100">Recent reports</h2>
            <Button variant="ghost" size="xs" onClick={() => navigate('/reports')}>All reports</Button>
          </header>
          {recentReports.length === 0 ? (
            <p className="text-sm text-surface-500 py-4">No reports yet.</p>
          ) : (
            <ul className="divide-y divide-surface-800">
              {recentReports.map((r, i) => (
                <li key={r.project_name || i} className="flex items-center justify-between gap-4 py-3">
                  <span className="min-w-0">
                    <span className="block text-sm font-medium text-surface-200 truncate">{r.project_name}</span>
                    <span className="block text-xs text-surface-500 mt-1">{formatDate(r.generated_at)}</span>
                  </span>
                  <span className="shrink-0 text-xs text-surface-500">Report</span>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  )
}

import { useState, useMemo } from 'react'
import { useNavigate } from 'react-router-dom'
import { useProjects } from '../hooks/useProjects'
import { Button } from '../components/common/Button'
import { PageSpinner } from '../components/common/Spinner'
import { EmptyState } from '../components/common/EmptyState'
import { Modal } from '../components/common/Modal'
import { formatDate, statusLabel } from '../utils/formatters'

export default function Projects() {
  const navigate = useNavigate()
  const { projects, loading, error, refresh, remove, removeAll } = useProjects()
  const [search, setSearch] = useState('')
  const [filterLang, setFilterLang] = useState('')
  const [deleteTarget, setDeleteTarget] = useState(null)
  const [deleting, setDeleting] = useState(false)
  const [showDeleteAll, setShowDeleteAll] = useState(false)
  const [deletingAll, setDeletingAll] = useState(false)

  const filtered = useMemo(() => {
    return projects.filter(p => {
      if (search && !p.project_name.toLowerCase().includes(search.toLowerCase())) return false
      if (filterLang && p.language !== filterLang) return false
      return true
    })
  }, [projects, search, filterLang])

  const FILTER_LABELS = { repository: 'Repository', cpp: 'Workspace' }

  const langs = useMemo(() => {
    return [...new Set(projects.map(p => p.language).filter(Boolean))]
  }, [projects])

  const handleDelete = async () => {
    if (!deleteTarget) return
    setDeleting(true)
    await remove(deleteTarget)
    setDeleting(false)
    setDeleteTarget(null)
  }

  const handleDeleteAll = async () => {
    setDeletingAll(true)
    await removeAll()
    setDeletingAll(false)
    setShowDeleteAll(false)
  }

  if (loading) return <PageSpinner />

  return (
    <div className="flex-1 overflow-y-auto px-8 py-8 space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-surface-100">Projects</h1>
          <p className="text-sm text-surface-500 mt-1">{projects.length} total projects</p>
        </div>
        <Button variant="primary" onClick={() => navigate('/workspace')}>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><line x1="12" y1="5" x2="12" y2="19" /><line x1="5" y1="12" x2="19" y2="12" /></svg>
          New Project
        </Button>
      </div>

      <div className="flex gap-3">
        <div className="relative flex-1 max-w-md">
          <svg className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-surface-500" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><circle cx="11" cy="11" r="8" /><line x1="21" y1="21" x2="16.65" y2="16.65" /></svg>
          <input
            type="text" value={search} onChange={e => setSearch(e.target.value)}
            placeholder="Search projects..."
            className="w-full bg-surface-900 border border-surface-700 rounded-md pl-9 pr-3 py-1.5 text-sm text-surface-200 placeholder-surface-600 focus:outline-none focus:border-accent-500/50"
          />
        </div>
        <select value={filterLang} onChange={e => setFilterLang(e.target.value)}
          className="bg-surface-900 border border-surface-700 rounded-md px-3 py-1.5 text-sm text-surface-200 focus:outline-none focus:border-accent-500/50"
        >
          <option value="">All</option>
          {langs.map(l => <option key={l} value={l}>{FILTER_LABELS[l] || l || 'auto'}</option>)}
        </select>
        <Button variant="ghost" size="sm" onClick={refresh}>Refresh</Button>
        <Button variant="danger" size="sm" disabled={projects.length === 0} onClick={() => setShowDeleteAll(true)}>
          Delete All
        </Button>
      </div>

      {filtered.length === 0 ? (
        <EmptyState
          icon={<svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1" strokeLinecap="round"><path d="M3 7v10a2 2 0 002 2h14a2 2 0 002-2V9a2 2 0 00-2-2h-6l-2-2H5a2 2 0 00-2 2z" /></svg>}
          title={search || filterLang ? 'No matching projects' : 'No projects yet'}
          description={search || filterLang ? 'Try adjusting your search or filters.' : 'Create your first project in the workspace.'}
          action={!search && !filterLang ? <Button variant="primary" onClick={() => navigate('/workspace')}>Go to Workspace</Button> : null}
        />
      ) : (
        <>
        <div className="hidden md:grid md:grid-cols-[minmax(0,2fr)_repeat(4,minmax(0,1fr))_auto] gap-5 border-b border-surface-700 py-2 text-xs text-surface-500">
          <span>Project</span><span>Language</span><span>Status</span><span>Tests</span><span>Pass rate</span><span />
        </div>
        <div className="divide-y divide-surface-700 border-b border-surface-700">
          {filtered.map((p, i) => (
            <article key={p.project_name || i} className="grid grid-cols-1 md:grid-cols-[minmax(0,2fr)_repeat(4,minmax(0,1fr))_auto] items-center gap-3 md:gap-5 py-4">
              <div className="min-w-0">
                <h3 className="text-sm font-semibold text-surface-200 truncate">{p.project_name}</h3>
                <p className="text-xs text-surface-500 mt-1">{formatDate(p.created_at)}</p>
              </div>
              <p className="text-sm text-surface-500">{p.language || 'Auto'}</p>
              <p className="text-sm text-surface-500">{statusLabel(p.status)}</p>
              <p className="text-sm text-surface-500">{p.generated_tests || 0}</p>
              <p className={p.success_rate >= 50 ? 'text-sm text-accent-700' : 'text-sm text-surface-500'}>{p.success_rate || 0}% passed</p>
              <div className="flex gap-2">
                <Button variant="secondary" size="xs" onClick={() => navigate('/projects/' + encodeURIComponent(p.project_name))}>Open</Button>
                <Button variant="danger" size="xs" onClick={() => setDeleteTarget(p.project_name)}>Delete</Button>
              </div>
            </article>
          ))}
        </div>
        </>
      )}

      <Modal open={!!deleteTarget} onClose={() => setDeleteTarget(null)} title="Delete Project">
        <p className="text-sm text-surface-400 mb-5">Are you sure you want to delete <strong className="text-surface-200">{deleteTarget}</strong>? This will permanently remove all generated artifacts.</p>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setDeleteTarget(null)}>Cancel</Button>
          <Button variant="danger" loading={deleting} onClick={handleDelete}>Delete</Button>
        </div>
      </Modal>

      <Modal open={showDeleteAll} onClose={() => setShowDeleteAll(false)} title="Delete All Projects?">
        <p className="text-sm text-surface-400 mb-5">This will permanently delete all projects, generated code, reports, test cases, execution results, and crash analysis history. This action cannot be undone.</p>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setShowDeleteAll(false)}>Cancel</Button>
          <Button variant="danger" loading={deletingAll} onClick={handleDeleteAll}>Delete All</Button>
        </div>
      </Modal>
    </div>
  )
}

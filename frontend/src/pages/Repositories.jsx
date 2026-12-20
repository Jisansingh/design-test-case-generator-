import { useState, useEffect, useRef, useCallback } from 'react'
import { useNavigate } from 'react-router-dom'
import { Badge } from '../components/common/Badge'
import { Button } from '../components/common/Button'
import { Spinner, PageSpinner } from '../components/common/Spinner'
import { EmptyState } from '../components/common/EmptyState'
import { Modal } from '../components/common/Modal'
import { formatDate, statusLabel } from '../utils/formatters'
import * as api from '../api'

function formatRepoError(e, fallback) {
  const detail = e?.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail) && detail[0]?.msg) return detail[0].msg
  if (e?.code === 'ERR_NETWORK' || e?.message === 'Network Error') {
    return 'Unable to connect to the backend API at /api/repositories. Start the FastAPI server on port 8000 and retry.'
  }
  return e?.message || fallback
}

function AnalysisSummary({ r }) {
  if (!r.languages && !r.supported_files && !r.context_files) return null
  const items = [
    { label: 'Supported', value: r.supported_files },
    { label: 'Context', value: r.context_files },
    { label: 'Unsupported', value: r.unsupported_files },
    { label: 'Ignored', value: r.ignored_files },
  ]
  return (
    <div className="mt-2.5 pt-2.5 border-t border-surface-800 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
      {r.languages?.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {r.languages.map((lang) => (
            <Badge key={lang} variant="default">
              {lang}
            </Badge>
          ))}
        </div>
      )}
      {items.map((i) => (
        <span key={i.label} className="text-surface-500 font-mono">
          {i.label}: <span className="text-surface-300">{i.value ?? 'n/a'}</span>
        </span>
      ))}
    </div>
  )
}

const STATUS_BADGE_VARIANT = {
  READY_FOR_ANALYSIS: 'warning',
  ANALYZING: 'info',
  READY_FOR_INDEXING: 'success',
  INDEXING: 'info',
  READY: 'success',
}

export default function Repositories() {
  const navigate = useNavigate()
  const [repos, setRepos] = useState([])
  const [loading, setLoading] = useState(true)
  const [loadFailed, setLoadFailed] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [uploadProgress, setUploadProgress] = useState(0)
  const [error, setError] = useState(null)
  const [successMsg, setSuccessMsg] = useState(null)
  const [dragOver, setDragOver] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState(null)
  const [deleting, setDeleting] = useState(false)
  const [analyzingId, setAnalyzingId] = useState(null)
  const [indexingId, setIndexingId] = useState(null)
  const [searchQuery, setSearchQuery] = useState('')
  const fileInputRef = useRef(null)

  const fetchRepos = useCallback(async () => {
    setLoading(true)
    setError(null)
    setLoadFailed(false)
    try {
      const res = await api.getRepositories()
      if (res.success) {
        setRepos(res.data || [])
      } else {
        setLoadFailed(true)
        setError(res.error?.message || 'Failed to fetch repositories')
      }
    } catch (e) {
      setLoadFailed(true)
      setError(formatRepoError(e, 'Failed to load repositories'))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchRepos()
  }, [fetchRepos])

  const handleUpload = async (file) => {
    if (!file) return
    if (!file.name.toLowerCase().endsWith('.zip')) {
      setError('Only ZIP archives (.zip) are accepted.')
      return
    }

    setUploading(true)
    setError(null)
    setSuccessMsg(null)
    setUploadProgress(0)

    try {
      const res = await api.uploadRepository(file, (e) => {
        if (e.total) setUploadProgress(Math.round((e.loaded / e.total) * 100))
      })
      if (res.success) {
        setSuccessMsg(`Repository "${res.data.repository_name}" uploaded.`)
        await fetchRepos()
      } else {
        setError(res.error?.message || 'Upload failed')
      }
    } catch (e) {
      setError(formatRepoError(e, 'Upload failed'))
    } finally {
      setUploading(false)
      setUploadProgress(0)
      if (fileInputRef.current) fileInputRef.current.value = ''
    }
  }

  const handleAnalyze = async (repoId) => {
    setAnalyzingId(repoId)
    setError(null)
    setSuccessMsg(null)
    try {
      const res = await api.analyzeRepository(repoId)
      if (res.success) {
        setSuccessMsg('Repository analysis complete.')
        await fetchRepos()
      } else {
        setError(res.error?.message || 'Analysis failed')
      }
    } catch (e) {
      setError(formatRepoError(e, 'Analysis failed'))
    } finally {
      setAnalyzingId(null)
    }
  }

  const handleIndex = async (repoId) => {
    setIndexingId(repoId)
    setError(null)
    setSuccessMsg(null)
    try {
      const res = await api.indexRepository(repoId)
      if (res.success) {
        setSuccessMsg('Repository indexed.')
        await fetchRepos()
      } else {
        setError(res.error?.message || 'Indexing failed')
      }
    } catch (e) {
      setError(formatRepoError(e, 'Indexing failed'))
    } finally {
      setIndexingId(null)
    }
  }

  const handleDelete = async () => {
    if (!deleteTarget) return
    setDeleting(true)
    try {
      const res = await api.deleteRepository(deleteTarget)
      if (res.success) {
        setRepos((prev) => prev.filter((r) => r.repository_id !== deleteTarget))
        setSuccessMsg('Repository deleted.')
      } else {
        setError(res.error?.message || 'Delete failed')
      }
    } catch (e) {
      setError(formatRepoError(e, 'Delete failed'))
    } finally {
      setDeleting(false)
      setDeleteTarget(null)
    }
  }

  const formatSize = (bytes) => {
    if (bytes < 1024) return `${bytes} B`
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  }

  if (loading) return <PageSpinner />

  return (
    <div className="flex-1 overflow-y-auto px-6 py-5 space-y-4">
      <header className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-surface-700">
        <div>
          <h1 className="text-base font-semibold text-surface-100">Repositories</h1>
          <p className="text-xs text-surface-400 mt-0.5">
            {repos.length} uploaded repositories · Inventory-only until sandboxed execution is enabled.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="secondary" size="xs" onClick={() => navigate('/inventory')}>
            View Inventory
          </Button>
          <input
            ref={fileInputRef}
            type="file"
            accept=".zip"
            className="hidden"
            onChange={(e) => handleUpload(e.target.files[0])}
          />
          <Button variant="primary" size="xs" onClick={() => fileInputRef.current?.click()} disabled={uploading}>
            Upload ZIP
          </Button>
        </div>
      </header>

      {successMsg && (
        <div className="border border-accent-500/40 bg-accent-500/10 rounded-sm px-3.5 py-2 text-xs text-accent-400 flex items-center justify-between">
          <span>{successMsg}</span>
          <button type="button" onClick={() => setSuccessMsg(null)} className="text-accent-300 hover:text-accent-100 cursor-pointer">
            Dismiss
          </button>
        </div>
      )}

      {error && (
        <div className="border border-red-500/40 bg-red-500/10 rounded-sm p-3.5 text-xs text-red-300 flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="font-semibold text-red-400">
              {loadFailed ? 'Could not load repositories' : 'Repository action failed'}
            </div>
            <p className="mt-0.5">{error}</p>
          </div>
          <div className="flex items-center gap-2">
            {loadFailed && (
              <Button variant="secondary" size="xs" onClick={fetchRepos}>
                Retry
              </Button>
            )}
            <Button variant="ghost" size="xs" onClick={() => setError(null)}>
              Dismiss
            </Button>
          </div>
        </div>
      )}

      <div
        onDrop={(e) => {
          e.preventDefault()
          setDragOver(false)
          handleUpload(e.dataTransfer.files[0])
        }}
        onDragOver={(e) => {
          e.preventDefault()
          setDragOver(true)
        }}
        onDragLeave={() => setDragOver(false)}
        onClick={() => !uploading && fileInputRef.current?.click()}
        className={`border border-dashed rounded-sm p-5 text-center transition-colors ${
          dragOver
            ? 'border-accent-500 bg-accent-500/5'
            : 'border-surface-600 hover:border-surface-500 bg-surface-900'
        } ${uploading ? 'opacity-60 pointer-events-none' : 'cursor-pointer'}`}
      >
        {uploading ? (
          <div className="flex flex-col items-center gap-2">
            <Spinner size="sm" />
            <p className="text-xs font-mono text-surface-300">Uploading... {uploadProgress}%</p>
          </div>
        ) : (
          <p className="text-xs text-surface-300">
            Drop a <span className="font-mono text-surface-100">.zip</span> archive here or click to browse
          </p>
        )}
      </div>

      {repos.length > 0 && (
        <div className="flex items-center justify-between gap-3">
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Filter repositories by name or ID..."
            className="w-full max-w-sm bg-surface-900 border border-surface-700 rounded-sm px-3 py-1.5 text-xs font-mono text-surface-100 placeholder-surface-500 focus:outline-none focus:border-accent-500"
          />
          <span className="text-xs font-mono text-surface-400">
            Showing {repos.filter((r) => !searchQuery || r.repository_name?.toLowerCase().includes(searchQuery.toLowerCase()) || r.repository_id?.includes(searchQuery)).length} of {repos.length}
          </span>
        </div>
      )}

      {!loadFailed && repos.length === 0 ? (
        <EmptyState
          title="No repositories uploaded"
          description="Upload a C/C++ repository ZIP for static function inventory, or run the trusted string_utils fixture directly."
          action={
            <Button variant="primary" size="xs" onClick={() => navigate('/run?fixture=string_utils&function=trim&autorun=1')}>
              Run string_utils fixture
            </Button>
          }
        />
      ) : (
        <div className="border border-surface-700 bg-surface-900 rounded-sm divide-y divide-surface-800">
          {repos
            .filter(
              (r) =>
                !searchQuery ||
                r.repository_name?.toLowerCase().includes(searchQuery.toLowerCase()) ||
                r.repository_id?.includes(searchQuery)
            )
            .map((r) => (
            <article key={r.repository_id} className="p-3.5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2.5">
                    <h3 className="text-sm font-semibold text-surface-100">{r.repository_name}</h3>
                    <Badge variant={STATUS_BADGE_VARIANT[r.status] || 'default'}>{statusLabel(r.status)}</Badge>
                  </div>
                  <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs font-mono text-surface-400">
                    <span>id: {r.repository_id.slice(0, 8)}</span>
                    <span>size: {formatSize(r.repository_size)}</span>
                    <span>files: {r.total_files}</span>
                    <span>uploaded: {formatDate(r.upload_time)}</span>
                  </div>
                  <AnalysisSummary r={r} />
                </div>
                <div className="flex items-center gap-1.5">
                  <Button
                    variant="secondary"
                    size="xs"
                    onClick={() => navigate(`/repositories/${r.repository_id}/explore`)}
                  >
                    Browse
                  </Button>
                  {(r.status === 'READY_FOR_ANALYSIS' || !r.languages) && (
                    <Button
                      variant="primary"
                      size="xs"
                      loading={analyzingId === r.repository_id}
                      onClick={() => handleAnalyze(r.repository_id)}
                    >
                      Analyze
                    </Button>
                  )}
                  {r.status === 'READY_FOR_INDEXING' && (
                    <Button
                      variant="primary"
                      size="xs"
                      loading={indexingId === r.repository_id}
                      onClick={() => handleIndex(r.repository_id)}
                    >
                      Index
                    </Button>
                  )}
                  <Button variant="danger" size="xs" onClick={() => setDeleteTarget(r.repository_id)}>
                    Delete
                  </Button>
                </div>
              </div>
            </article>
          ))}
        </div>
      )}

      <Modal open={!!deleteTarget} onClose={() => setDeleteTarget(null)} title="Delete Repository">
        <p className="text-xs text-surface-300 mb-4">
          Permanently remove this repository and its extracted source files?
        </p>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" size="xs" onClick={() => setDeleteTarget(null)}>
            Cancel
          </Button>
          <Button variant="danger" size="xs" loading={deleting} onClick={handleDelete}>
            Delete
          </Button>
        </div>
      </Modal>
    </div>
  )
}

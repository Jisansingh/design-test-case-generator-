import { useEffect, useState } from 'react'
import * as api from '../api'
import { useWorkspace } from '../context/WorkspaceContext'
import { Badge } from '../components/common/Badge'
import { Button } from '../components/common/Button'
import { Card } from '../components/common/Card'

export default function Settings() {
  const { settings, saveSettings } = useWorkspace()
  const isDark = settings.dark_theme !== false
  const [config, setConfig] = useState(null)
  const [configError, setConfigError] = useState(null)

  useEffect(() => {
    let active = true
    api
      .getVerificationConfig()
      .then((res) => {
        if (active && res?.success) setConfig(res.data)
      })
      .catch(() => {
        if (active) setConfigError('Backend config unavailable (start FastAPI on port 8000).')
      })
    return () => {
      active = false
    }
  }, [])

  return (
    <div className="flex-1 overflow-y-auto px-6 py-5 space-y-4">
      <header className="pb-3 border-b border-surface-700">
        <h1 className="text-base font-semibold text-surface-100">Settings</h1>
        <p className="text-xs text-surface-400 mt-0.5">
          Console appearance and live verification runtime configuration from `/verification/config`.
        </p>
      </header>

      <Card className="space-y-4">
        <div className="flex items-center justify-between">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-surface-300">
            Verification Runtime (Backend)
          </h2>
          {configError && <span className="text-[11px] font-mono text-amber-400">{configError}</span>}
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
          <div className="border border-surface-700 bg-surface-950 rounded-sm p-3">
            <div className="text-surface-400">Default Verification Language</div>
            <div className="mt-1 flex items-center gap-2">
              <span className="font-mono font-semibold text-surface-100">
                {config ? config.default_language.toUpperCase() : '—'}
              </span>
              {config && (
                <Badge variant="success">
                  {config.supported_languages?.join(' / ') || 'c / cpp'}
                </Badge>
              )}
            </div>
            <p className="text-[11px] text-surface-400 mt-1.5">
              Trusted fixture pipeline compiles and executes C++17 via g++.
            </p>
          </div>

          <div className="border border-surface-700 bg-surface-950 rounded-sm p-3">
            <div className="text-surface-400">Active LLM Model</div>
            <div className="mt-1 flex items-center gap-2">
              <span className="font-mono font-semibold text-surface-100">
                {config?.model || '—'}
              </span>
              {config && <Badge variant="info">Groq</Badge>}
            </div>
            <p className="text-[11px] text-surface-400 mt-1.5">
              Sourced from backend `get_groq_model()` (`GROQ_MODEL` env var).
            </p>
          </div>
        </div>

        {config && (
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 pt-2 border-t border-surface-800 text-xs">
            <div className="flex items-center justify-between border border-surface-700 bg-surface-950 rounded-sm px-3 py-2">
              <span className="text-surface-400">Coverage (gcov)</span>
              <Badge variant={config.coverage_available ? 'success' : 'warning'}>
                {config.coverage_available ? 'available' : 'unavailable'}
              </Badge>
            </div>
            <div className="flex items-center justify-between border border-surface-700 bg-surface-950 rounded-sm px-3 py-2">
              <span className="text-surface-400">Sanitizers (g++)</span>
              <Badge variant={config.sanitizers_available ? 'success' : 'warning'}>
                {config.sanitizers_available ? 'available' : 'unavailable'}
              </Badge>
            </div>
            <div className="flex items-center justify-between border border-surface-700 bg-surface-950 rounded-sm px-3 py-2">
              <span className="text-surface-400">Static (cppcheck)</span>
              <Badge variant={config.static_analysis_available ? 'success' : 'warning'}>
                {config.static_analysis_available ? 'available' : 'unavailable'}
              </Badge>
            </div>
          </div>
        )}
      </Card>

      <Card className="space-y-3">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-surface-300">
          Appearance
        </h2>
        <div className="flex items-center justify-between gap-4">
          <div>
            <div className="text-xs font-medium text-surface-100">Console Theme</div>
            <p className="text-[11px] text-surface-400 mt-0.5">
              Dark-first verification console is the default; switch to light if needed.
            </p>
          </div>
          <div className="flex items-center gap-1.5">
            <Button
              variant={isDark ? 'primary' : 'secondary'}
              size="xs"
              onClick={() => saveSettings({ dark_theme: true, theme_explicit: true })}
            >
              Dark
            </Button>
            <Button
              variant={!isDark ? 'primary' : 'secondary'}
              size="xs"
              onClick={() => saveSettings({ dark_theme: false, theme_explicit: true })}
            >
              Light
            </Button>
          </div>
        </div>
      </Card>

      <Card className="space-y-2.5">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-surface-300">
          Execution Boundaries
        </h2>
        <div className="text-xs text-surface-400 space-y-1">
          <p>
            • Boundary: <code className="text-surface-200">{config?.execution_boundary || 'trusted_fixtures_only'}</code>{' '}
            ({config?.trusted_fixtures?.join(', ') || 'calculator, string_utils'}).
          </p>
          <p>
            • Uploaded repositories are read-only static inventory (<code className="text-surface-200">GET /verification/inventory</code>) until sandboxed execution is enabled.
          </p>
        </div>
      </Card>
    </div>
  )
}

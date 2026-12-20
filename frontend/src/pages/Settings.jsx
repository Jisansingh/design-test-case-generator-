import { useWorkspace } from '../context/WorkspaceContext'
import { Badge } from '../components/common/Badge'
import { Button } from '../components/common/Button'
import { Card } from '../components/common/Card'

const BACKEND_DEFAULT_MODEL = 'openai/gpt-oss-20b'

export default function Settings() {
  const { settings, saveSettings } = useWorkspace()
  const isDark = settings.dark_theme !== false

  return (
    <div className="flex-1 overflow-y-auto px-6 py-5 space-y-4">
      <header className="pb-3 border-b border-surface-700">
        <h1 className="text-base font-semibold text-surface-100">Settings</h1>
        <p className="text-xs text-surface-400 mt-0.5">
          Console appearance and active verification runtime configuration.
        </p>
      </header>

      <Card className="space-y-4">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-surface-300">
          Verification Runtime (Backend)
        </h2>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
          <div className="border border-surface-700 bg-surface-950 rounded-sm p-3">
            <div className="text-surface-400">Default Verification Language</div>
            <div className="mt-1 flex items-center gap-2">
              <span className="font-mono font-semibold text-surface-100">C / C++</span>
              <Badge variant="success">Phase B Active</Badge>
            </div>
            <p className="text-[11px] text-surface-400 mt-1.5">
              Trusted fixture pipeline compiles and executes C++17 via g++ with gcov, ASan/UBSan, and cppcheck.
            </p>
          </div>

          <div className="border border-surface-700 bg-surface-950 rounded-sm p-3">
            <div className="text-surface-400">Default LLM Model</div>
            <div className="mt-1 flex items-center gap-2">
              <span className="font-mono font-semibold text-surface-100">{BACKEND_DEFAULT_MODEL}</span>
              <Badge variant="info">Groq</Badge>
            </div>
            <p className="text-[11px] text-surface-400 mt-1.5">
              Configured on the backend via <code className="text-surface-200">GROQ_MODEL</code> (defaults to{' '}
              <code className="text-surface-200">{BACKEND_DEFAULT_MODEL}</code>).
            </p>
          </div>
        </div>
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
            • Only checked-in trusted fixtures (<code className="text-surface-200">calculator</code>,{' '}
            <code className="text-surface-200">string_utils</code>) can execute via{' '}
            <code className="text-surface-200">POST /verification/runs</code>.
          </p>
          <p>
            • Uploaded repositories are read-only static inventory (<code className="text-surface-200">GET /verification/inventory</code>) until sandboxed execution is enabled.
          </p>
        </div>
      </Card>
    </div>
  )
}

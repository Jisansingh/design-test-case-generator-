import { NavLink } from 'react-router-dom'

const links = [
  { to: '/', label: 'Dashboard', icon: 'M3 12l2-2m0 0l7-7 7 7M5 10v10a1 1 0 001 1h3m10-11l2 2m-2-2v10a1 1 0 01-1 1h-3m-6 0a1 1 0 001-1v-4a1 1 0 011-1h2a1 1 0 011 1v4a1 1 0 001 1m-6 0h6' },
  { to: '/run', label: 'Run', icon: 'M5 3l14 9-14 9V3z' },
  { to: '/inventory', label: 'Inventory', icon: 'M4 6h16M4 10h16M4 14h16M4 18h16' },
  { to: '/repositories', label: 'Repositories', icon: 'M22 19a2 2 0 01-2 2H4a2 2 0 01-2-2V5a2 2 0 012-2h5l2 3h9a2 2 0 012 2z' },
  { to: '/projects', label: 'Projects', icon: 'M3 7v10a2 2 0 002 2h14a2 2 0 002-2V9a2 2 0 00-2-2h-6l-2-2H5a2 2 0 00-2 2z' },
  { to: '/reports', label: 'Reports', icon: 'M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z' },
  { to: '/settings', label: 'Settings', icon: 'M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.066 2.573c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.573 1.066c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.066-2.573c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z' },
]

export function Sidebar() {
  return (
    <aside className="w-52 flex-shrink-0 bg-surface-900 border-r border-surface-700 flex flex-col">
      <div className="h-12 flex items-center justify-between px-4 border-b border-surface-700">
        <div className="flex items-center gap-2">
          <span className="h-2 w-2 rounded-full bg-accent-500" />
          <span className="text-xs font-semibold tracking-wide text-surface-100 uppercase">
            AI Testing Studio
          </span>
        </div>
      </div>

      <nav className="flex-1 py-2 px-2 space-y-0.5">
        {links.map((link) => (
          <NavLink
            key={link.to}
            to={link.to}
            end={link.to === '/'}
            className={({ isActive }) =>
              `flex items-center gap-2.5 px-2.5 py-1.5 rounded-sm text-xs font-medium transition-colors border-l-2 ${
                isActive
                  ? 'bg-surface-800 text-surface-50 border-accent-500'
                  : 'text-surface-400 hover:text-surface-100 hover:bg-surface-800/60 border-transparent'
              }`
            }
          >
            <svg
              width="15"
              height="15"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
              className="shrink-0"
            >
              <path d={link.icon} />
            </svg>
            {link.label}
          </NavLink>
        ))}
      </nav>

      <div className="px-4 py-2.5 border-t border-surface-700 text-[11px] font-mono text-surface-400 flex items-center justify-between">
        <span>C/C++ Console</span>
        <span className="text-accent-400">v2</span>
      </div>
    </aside>
  )
}

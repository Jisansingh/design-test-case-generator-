export function Spinner({ size = 'md', className = '' }) {
  const sizes = { sm: 'h-3.5 w-3.5', md: 'h-5 w-5', lg: 'h-8 w-8' }
  return (
    <svg className={`animate-spin text-accent-500 ${sizes[size]} ${className}`} viewBox="0 0 24 24" fill="none">
      <circle className="opacity-20" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="3" />
      <path className="opacity-80" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
    </svg>
  )
}

export function PageSpinner() {
  return (
    <div className="flex-1 flex items-center justify-center">
      <div className="flex items-center gap-3 text-xs font-mono text-surface-400">
        <Spinner size="md" />
        <span>Loading...</span>
      </div>
    </div>
  )
}

export function InlineSpinner({ text }) {
  return (
    <div className="flex items-center gap-2 text-xs font-mono text-surface-400">
      <Spinner size="sm" />
      <span>{text || 'Loading...'}</span>
    </div>
  )
}

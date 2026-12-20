export function Button({
  children,
  variant = 'primary',
  size = 'sm',
  type = 'button',
  disabled,
  onClick,
  className = '',
  loading,
}) {
  const base =
    'inline-flex items-center justify-center gap-1.5 font-medium rounded-sm border transition-colors duration-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent-500 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer'

  const variants = {
    primary: 'bg-accent-600 hover:bg-accent-500 text-white border-accent-500/40',
    secondary: 'bg-surface-800 hover:bg-surface-700 text-surface-200 border-surface-600',
    ghost: 'bg-transparent hover:bg-surface-800 text-surface-300 border-transparent',
    danger: 'bg-red-500/10 hover:bg-red-500/20 text-red-400 border-red-500/30',
  }

  const sizes = {
    xs: 'px-2 py-1 text-xs',
    sm: 'px-3 py-1.5 text-xs',
    md: 'px-4 py-2 text-sm',
    lg: 'px-5 py-2.5 text-sm',
  }

  return (
    <button
      type={type}
      onClick={onClick}
      disabled={disabled || loading}
      className={`${base} ${variants[variant]} ${sizes[size]} ${className}`}
    >
      {loading && (
        <svg className="animate-spin h-3.5 w-3.5 shrink-0" viewBox="0 0 24 24" fill="none">
          <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
          <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
        </svg>
      )}
      {children}
    </button>
  )
}

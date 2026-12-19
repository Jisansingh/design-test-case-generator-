export function Badge({ children, variant = 'default', className = '' }) {
  const variants = {
    default: 'text-surface-500',
    success: 'text-accent-700',
    danger: 'text-red-700',
    warning: 'text-yellow-800',
    info: 'text-blue-700',
  }

  return (
    <span className={`inline-flex items-center text-xs font-medium ${variants[variant]} ${className}`}>
      {children}
    </span>
  )
}

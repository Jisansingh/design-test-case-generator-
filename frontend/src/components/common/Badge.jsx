export function Badge({ children, variant = 'default', className = '' }) {
  const styles = {
    default: {
      backgroundColor: 'var(--badge-default-bg)',
      color: 'var(--badge-default-fg)',
      borderColor: 'var(--badge-default-border)',
    },
    success: {
      backgroundColor: 'var(--badge-success-bg)',
      color: 'var(--badge-success-fg)',
      borderColor: 'var(--badge-success-border)',
    },
    danger: {
      backgroundColor: 'var(--badge-danger-bg)',
      color: 'var(--badge-danger-fg)',
      borderColor: 'var(--badge-danger-border)',
    },
    warning: {
      backgroundColor: 'var(--badge-warning-bg)',
      color: 'var(--badge-warning-fg)',
      borderColor: 'var(--badge-warning-border)',
    },
    info: {
      backgroundColor: 'var(--badge-info-bg)',
      color: 'var(--badge-info-fg)',
      borderColor: 'var(--badge-info-border)',
    },
  }

  return (
    <span
      style={styles[variant] || styles.default}
      className={`inline-flex items-center px-1.5 py-0.5 rounded-sm border font-mono text-[11px] leading-tight font-medium whitespace-nowrap ${className}`}
    >
      {children}
    </span>
  )
}

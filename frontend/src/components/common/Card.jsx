export function Card({ children, className = '', padding = true, hover = false, onClick }) {
  return (
    <div
      onClick={onClick}
      className={`bg-surface-900 border border-surface-700 rounded-sm ${
        padding ? 'p-4' : ''
      } ${hover ? 'hover:border-surface-600 cursor-pointer transition-colors' : ''} ${className}`}
    >
      {children}
    </div>
  )
}

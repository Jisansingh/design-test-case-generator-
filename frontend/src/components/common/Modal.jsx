import { useEffect } from 'react'

export function Modal({ open, onClose, title, children, wide }) {
  useEffect(() => {
    if (open) document.body.style.overflow = 'hidden'
    else document.body.style.overflow = ''
    return () => {
      document.body.style.overflow = ''
    }
  }, [open])

  if (!open) return null

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div className="fixed inset-0 bg-black/60" onClick={onClose} />
      <div
        className={`relative bg-surface-900 border border-surface-600 rounded-sm shadow-2xl max-h-[85vh] overflow-y-auto p-5 ${
          wide ? 'w-[720px] max-w-full' : 'w-[480px] max-w-full'
        }`}
      >
        <div className="flex items-center justify-between pb-3 mb-4 border-b border-surface-700">
          <h2 className="text-sm font-semibold text-surface-100">{title}</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close modal"
            className="text-surface-400 hover:text-surface-100 transition-colors cursor-pointer"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
              <line x1="18" y1="6" x2="6" y2="18" />
              <line x1="6" y1="6" x2="18" y2="18" />
            </svg>
          </button>
        </div>
        {children}
      </div>
    </div>
  )
}

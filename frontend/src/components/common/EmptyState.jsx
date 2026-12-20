export function EmptyState({ icon, title, description, action }) {
  return (
    <div className="border border-surface-700 bg-surface-900 rounded-sm p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
      <div className="flex items-start gap-3">
        {icon && <div className="text-surface-500 mt-0.5 shrink-0">{icon}</div>}
        <div>
          <h3 className="text-sm font-semibold text-surface-100">{title}</h3>
          {description && <p className="text-xs text-surface-400 mt-1 max-w-xl">{description}</p>}
        </div>
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  )
}

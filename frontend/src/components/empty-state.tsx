import type { ReactNode } from 'react'

/** Empty state with guidance (design §2.1.4). */
export function EmptyState({ title, guidance, action }: { title: string; guidance?: string; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-2 rounded-lg border border-dashed px-6 py-10 text-center">
      <p className="text-sm font-medium">{title}</p>
      {guidance && <p className="text-muted-foreground max-w-md text-sm">{guidance}</p>}
      {action && <div className="mt-2">{action}</div>}
    </div>
  )
}
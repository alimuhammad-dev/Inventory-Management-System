import { ShieldAlert } from 'lucide-react'

/**
 * Actionable "no permission" state for role-gated surfaces. The server
 * remains the enforcer — this is UX-level guidance only (design §2.1.4).
 */
export function NoPermission({ action }: { action: string }) {
  return (
    <div className="text-muted-foreground flex items-start gap-2 rounded-lg border border-dashed px-4 py-3 text-sm">
      <ShieldAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <span>
        You don't have permission to {action}. Ask an <strong>owner</strong> or{' '}
        <strong>inventory manager</strong> to make this change.
      </span>
    </div>
  )
}
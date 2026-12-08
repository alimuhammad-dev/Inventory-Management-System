import { cn } from '@/lib/utils'

/**
 * Semantic badge colors (tasks.md §5.5): lifecycle states map to consistent
 * hues — in-progress amber, complete emerald, cancelled rose, waiting blue.
 * CSV import lifecycle (tasks.md §6.3): validated amber (awaiting commit),
 * committed emerald, rejected/failed rose, validating muted. Team lifecycle
 * (tasks.md §6.6): pending amber, used emerald, expired/removed rose,
 * suspended rose (blocked). Unknown statuses fall back to muted.
 */
const BADGE_STYLES: Record<string, string> = {
  active: 'bg-emerald-100 text-emerald-800',
  submitted: 'bg-blue-100 text-blue-800',
  confirmed: 'bg-blue-100 text-blue-800',
  partially_received: 'bg-amber-100 text-amber-800',
  partially_fulfilled: 'bg-amber-100 text-amber-800',
  received: 'bg-emerald-100 text-emerald-800',
  fulfilled: 'bg-emerald-100 text-emerald-800',
  cancelled: 'bg-rose-100 text-rose-800',
  validating: 'bg-muted text-muted-foreground',
  validated: 'bg-amber-100 text-amber-800',
  committed: 'bg-emerald-100 text-emerald-800',
  rejected: 'bg-rose-100 text-rose-800',
  failed: 'bg-rose-100 text-rose-800',
  pending: 'bg-amber-100 text-amber-800',
  used: 'bg-emerald-100 text-emerald-800',
  expired: 'bg-rose-100 text-rose-800',
  removed: 'bg-rose-100 text-rose-800',
  suspended: 'bg-rose-100 text-rose-800',
}

export function StatusBadge({ status }: { status: string }) {
  return (
    <span
      className={cn(
        'inline-flex rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap',
        BADGE_STYLES[status] ?? 'bg-muted text-muted-foreground',
      )}
    >
      {status}
    </span>
  )
}
import { Button } from '@/components/ui/button'

/** Server-side pagination footer: "Showing x–y of z" + prev/next. */
export function PaginationFooter({
  page,
  limit,
  total,
  onPage,
}: {
  page: number
  limit: number
  total: number
  onPage: (page: number) => void
}) {
  const from = total === 0 ? 0 : page * limit + 1
  const to = Math.min((page + 1) * limit, total)
  const hasPrev = page > 0
  const hasNext = to < total

  return (
    <div className="text-muted-foreground flex items-center justify-between pt-2 text-sm">
      <span>
        Showing {from}–{to} of {total}
      </span>
      <div className="flex gap-2">
        <Button variant="outline" size="sm" disabled={!hasPrev} onClick={() => onPage(page - 1)}>
          Previous
        </Button>
        <Button variant="outline" size="sm" disabled={!hasNext} onClick={() => onPage(page + 1)}>
          Next
        </Button>
      </div>
    </div>
  )
}
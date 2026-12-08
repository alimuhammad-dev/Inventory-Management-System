import { cn } from '@/lib/utils'

/** Loading skeleton block (shimmer-free pulse — reduced-motion safe). */
export function Skeleton({ className }: { className?: string }) {
  return <div className={cn('bg-muted animate-pulse rounded-md', className)} />
}
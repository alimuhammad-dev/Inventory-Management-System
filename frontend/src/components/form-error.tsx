import { AlertCircle } from 'lucide-react'

/** Actionable inline form error (rendered from the API error envelope). */
export function FormError({ message }: { message: string | null }) {
  if (!message) {
    return null
  }
  return (
    <div role="alert" className="text-destructive flex items-start gap-2 text-sm">
      <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <span>{message}</span>
    </div>
  )
}
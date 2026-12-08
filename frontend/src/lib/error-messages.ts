import { ApiError } from '@/lib/api-client'

/**
 * Map an API error to an actionable, user-facing message.
 * 401 stays generic on purpose (identical error opacity, spec §5.1.1).
 */
export function describeApiError(
  error: unknown,
  fallback = 'Something went wrong. Please try again.',
): string {
  if (!(error instanceof ApiError)) {
    return fallback
  }
  // Insufficient stock surfaces the available quantity (design D12).
  if (error.code === 'insufficient_stock') {
    const line = error.details.find((detail) => detail.available !== undefined)
    if (line) {
      const requested = line.requested ?? 'the requested amount'
      return `Insufficient stock: ${requested} requested but only ${line.available} available.`
    }
    return error.message || fallback
  }
  // Over-receipt/over-ship surfaces the outstanding detail (tasks.md §5.5).
  if (error.code === 'over_receipt' || error.code === 'over_ship') {
    const line = error.details.find((detail) => detail.outstanding !== undefined)
    if (line) {
      const requested = line.requested ?? 'the requested amount'
      return `${error.message} — outstanding ${line.outstanding}, requested ${requested}.`
    }
    return error.message || fallback
  }
  switch (error.status) {
    case 401:
      return 'Invalid email or password.'
    case 403:
      return 'You do not have permission to perform this action.'
    case 429:
      return 'Too many attempts. Please wait a minute and try again.'
    case 422: {
      const fieldMessage = error.details.find((detail) => detail.message)?.message
      return fieldMessage ? `Please check your input: ${fieldMessage}` : error.message || fallback
    }
    default:
      return error.message || fallback
  }
}
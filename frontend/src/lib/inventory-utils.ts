/**
 * Inventory display helpers. Quantities are DecimalString (design D8) —
 * never coerced with Number()/parseFloat; comparisons go through
 * fixed-scale string arithmetic instead.
 */

import type { DecimalString, InventoryLevel } from '@/types/api'

/** Trim storage scale for display: "10.000000" → "10", "0.250000" → "0.25". */
export function formatQuantity(value: DecimalString): string {
  const negative = value.startsWith('-')
  const magnitude = negative ? value.slice(1) : value
  const [whole, fraction = ''] = magnitude.split('.')
  const trimmedFraction = fraction.replace(/0+$/, '')
  const out = trimmedFraction ? `${whole}.${trimmedFraction}` : whole
  return negative && out !== '0' ? `-${out}` : out
}

/**
 * Compare two non-negative decimal strings at the storage scale (6 dp)
 * without numeric coercion. Returns < 0, 0, or > 0 like a comparator.
 */
export function compareQuantities(a: DecimalString, b: DecimalString): number {
  const split = (value: string): [string, string] => {
    const [whole, fraction = ''] = value.split('.')
    return [whole.replace(/^0+(?=\d)/, ''), fraction.padEnd(6, '0')]
  }
  const [wholeA, fractionA] = split(a)
  const [wholeB, fractionB] = split(b)
  if (wholeA.length !== wholeB.length) {
    return wholeA.length < wholeB.length ? -1 : 1
  }
  if (wholeA !== wholeB) {
    return wholeA < wholeB ? -1 : 1
  }
  if (fractionA !== fractionB) {
    return fractionA < fractionB ? -1 : 1
  }
  return 0
}

/** Low stock per D5: a reorder rule exists and on_hand <= threshold (inclusive). */
export function isLowStock(level: InventoryLevel): boolean {
  if (!level.reorder_rule) {
    return false
  }
  return compareQuantities(level.on_hand, level.reorder_rule.threshold) <= 0
}

/** Movement timestamp with time — balances change within a day. */
export function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}
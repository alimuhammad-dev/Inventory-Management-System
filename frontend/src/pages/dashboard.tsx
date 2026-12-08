import { useQuery } from '@tanstack/react-query'
import { createColumnHelper } from '@tanstack/react-table'
import { Link, useSearchParams } from 'react-router-dom'
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'

import { DataTable, TABLE_FEATURES } from '@/components/data-table'
import { EmptyState } from '@/components/empty-state'
import { FormError } from '@/components/form-error'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Select } from '@/components/ui/select-native'
import { Skeleton } from '@/components/ui/skeleton'
import { useShell } from '@/layouts/app-shell'
import { getDashboardSummary } from '@/lib/analytics-api'
import { listWarehouses } from '@/lib/catalog-api'
import { describeApiError } from '@/lib/error-messages'
import { formatDateTime, formatQuantity } from '@/lib/inventory-utils'
import type { OnHandByUnit, StockMovement } from '@/types/api'

const DAY_MS = 86_400_000
const DEFAULT_DAYS = 14

const RANGE_PRESETS: { label: string; days: number }[] = [
  { label: 'Last 7 days', days: 7 },
  { label: 'Last 14 days', days: 14 },
  { label: 'Last 30 days', days: 30 },
]

const TYPE_STYLES: Record<string, string> = {
  receipt: 'bg-emerald-100 text-emerald-800',
  transfer_in: 'bg-emerald-100 text-emerald-800',
  fulfillment: 'bg-rose-100 text-rose-800',
  transfer_out: 'bg-rose-100 text-rose-800',
  adjustment: 'bg-muted text-muted-foreground',
}

const BADGE_BASE = 'inline-flex rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap'

/** ISO instants for a preset window ending now (today inclusive). */
function presetWindow(days: number): { from: string; to: string } {
  const to = Date.now()
  const from = to - (days - 1) * DAY_MS
  return { from: new Date(from).toISOString(), to: new Date(to).toISOString() }
}

/** "2026-12-07" → "Dec 7" — pinned to UTC so every viewer sees the same label. */
function formatTrendDate(date: string): string {
  return new Date(`${date}T00:00:00Z`).toLocaleDateString(undefined, {
    month: 'short',
    day: 'numeric',
    timeZone: 'UTC',
  })
}

/** Unit-safe on-hand join ("5 pcs · 1.5 kg") — never summed across units (D8/G10). */
function formatOnHand(entries: OnHandByUnit[]): string {
  if (entries.length === 0) {
    return '—'
  }
  return entries.map((entry) => `${formatQuantity(entry.total_on_hand)} ${entry.unit_code}`).join(' · ')
}

const columnHelper = createColumnHelper<typeof TABLE_FEATURES, StockMovement>()

const movementColumns = columnHelper.columns([
  columnHelper.accessor('occurred_at', {
    header: 'When',
    cell: (info) => formatDateTime(info.getValue()),
  }),
  columnHelper.accessor('sku', { header: 'SKU' }),
  columnHelper.accessor('warehouse_code', { header: 'Warehouse' }),
  columnHelper.accessor('type', {
    header: 'Type',
    cell: (info) => (
      <span
        className={`${BADGE_BASE} ${TYPE_STYLES[info.getValue()] ?? 'bg-muted text-muted-foreground'}`}
      >
        {info.getValue()}
      </span>
    ),
  }),
  columnHelper.accessor('quantity', {
    header: 'Quantity',
    cell: (info) => {
      const value = info.getValue()
      return (
        <span className={value.startsWith('-') ? 'text-rose-600' : 'text-emerald-600'}>
          {formatQuantity(value)}
        </span>
      )
    },
  }),
])

function MetricCard({ title, value, hint }: { title: string; value: string; hint?: string }) {
  return (
    <Card className="gap-2 py-4">
      <CardHeader>
        <CardTitle className="text-muted-foreground text-sm font-medium">{title}</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-1">
        <div className="text-2xl font-semibold tabular-nums">{value}</div>
        {hint && <p className="text-muted-foreground text-xs">{hint}</p>}
      </CardContent>
    </Card>
  )
}

/**
 * Organization dashboard (tasks.md §6.2, spec §5.10): unit-safe metric cards,
 * a daily movement trend, warehouse breakdown, and the latest movements.
 * Filters live in the URL so a shared link reproduces the exact view
 * (spec §5.10.1(5)) — defaults are intentionally NOT written back: a bare
 * /app URL means the backend's default window (last 14 days).
 */
export function DashboardPage() {
  const { organizationId } = useShell()
  const [searchParams, setSearchParams] = useSearchParams()

  const fromParam = searchParams.get('from')
  const toParam = searchParams.get('to')
  const warehouseId = searchParams.get('warehouseId') ?? ''

  const summaryQuery = useQuery({
    queryKey: ['org', organizationId, 'dashboard-summary', { from: fromParam, to: toParam, warehouseId }],
    queryFn: () =>
      getDashboardSummary({
        from: fromParam ?? undefined,
        to: toParam ?? undefined,
        warehouseId: warehouseId || undefined,
      }),
  })

  const warehousesQuery = useQuery({
    queryKey: ['org', organizationId, 'warehouses', 'active'],
    queryFn: () => listWarehouses({ status: 'active', limit: 100 }),
  })
  const warehouses = warehousesQuery.data?.items ?? []

  const applyPreset = (days: number) => {
    const { from, to } = presetWindow(days)
    setSearchParams((previous) => {
      const next = new URLSearchParams(previous)
      next.set('from', from)
      next.set('to', to)
      return next
    })
  }

  const selectWarehouse = (value: string) => {
    setSearchParams((previous) => {
      const next = new URLSearchParams(previous)
      if (value) {
        next.set('warehouseId', value)
      } else {
        next.delete('warehouseId')
      }
      return next
    })
  }

  // Highlight the preset matching the current window; no params = default 14.
  const windowDays =
    fromParam && toParam
      ? Math.round((Date.parse(toParam) - Date.parse(fromParam)) / DAY_MS) + 1
      : DEFAULT_DAYS

  const summary = summaryQuery.data
  const hasActivity = (summary?.recent_movements.length ?? 0) > 0

  // Number() is for chart geometry only — displayed values stay DecimalString (D8).
  const trendData = (summary?.movement_trend ?? []).map((point) => ({
    date: formatTrendDate(point.date),
    inbound: Number(point.inbound),
    outbound: Number(point.outbound),
  }))
  const breakdownData = (summary?.warehouse_breakdown ?? []).map((item) => ({
    code: item.code,
    value: Number(item.estimated_value),
  }))

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Dashboard</h1>
        <p className="text-muted-foreground text-sm">
          A unit-safe overview of your catalog, stock, and recent activity.
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <div className="flex gap-1" role="group" aria-label="Date range">
          {RANGE_PRESETS.map((preset) => (
            <Button
              key={preset.days}
              type="button"
              size="sm"
              variant={preset.days === windowDays ? 'default' : 'outline'}
              aria-pressed={preset.days === windowDays}
              onClick={() => applyPreset(preset.days)}
            >
              {preset.label}
            </Button>
          ))}
        </div>
        <Select
          className="w-56"
          aria-label="Filter by warehouse"
          value={warehouseId}
          onChange={(event) => selectWarehouse(event.target.value)}
        >
          <option value="">All warehouses</option>
          {warehouses.map((warehouse) => (
            <option key={warehouse.id} value={warehouse.id}>
              {warehouse.code} — {warehouse.name}
            </option>
          ))}
        </Select>
      </div>

      {summaryQuery.isPending && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            {RANGE_PRESETS.map((preset) => (
              <Card key={preset.days} className="gap-2 py-4">
                <CardHeader>
                  <Skeleton className="h-4 w-24" />
                </CardHeader>
                <CardContent>
                  <Skeleton className="h-8 w-20" />
                </CardContent>
              </Card>
            ))}
          </div>
          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardContent>
                <Skeleton className="h-64 w-full" />
              </CardContent>
            </Card>
            <Card>
              <CardContent>
                <Skeleton className="h-64 w-full" />
              </CardContent>
            </Card>
          </div>
        </>
      )}

      {summaryQuery.isError && <FormError message={describeApiError(summaryQuery.error)} />}

      {summary && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard title="Active SKUs" value={String(summary.total_active_skus)} />
            <MetricCard
              title="On hand"
              value={formatOnHand(summary.on_hand_by_unit)}
              hint="Grouped by unit of measure."
            />
            <MetricCard
              title="Estimated stock value"
              value={`${summary.estimated_stock_value.currency} ${formatQuantity(
                summary.estimated_stock_value.amount,
              )}`}
              hint="Estimated from current unit costs — not accounting-grade COGS."
            />
            <MetricCard
              title="Stock alerts"
              value={`${summary.low_stock_count} low · ${summary.out_of_stock_count} out`}
              hint="Low stock counts levels at or under their reorder rule."
            />
          </div>

          {summary.total_active_skus === 0 ? (
            <Card>
              <CardContent>
                <EmptyState
                  title="No data yet"
                  guidance={
                    'Add products and record stock activity — metrics appear as soon as your catalog has active SKUs.'
                  }
                  action={
                    <Button asChild size="sm">
                      <Link to="/app/products/new">Add your first product</Link>
                    </Button>
                  }
                />
              </CardContent>
            </Card>
          ) : (
            <>
              <div className="grid gap-4 lg:grid-cols-2">
                <Card>
                  <CardHeader>
                    <CardTitle>Movement trend</CardTitle>
                    <CardDescription>Daily inbound vs outbound over the selected window.</CardDescription>
                  </CardHeader>
                  <CardContent>
                    {hasActivity ? (
                      <div
                        className="h-64"
                        role="img"
                        aria-label="Daily inbound and outbound movement quantities"
                      >
                        <ResponsiveContainer width="100%" height="100%">
                          <AreaChart data={trendData} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
                            <CartesianGrid strokeDasharray="3 3" vertical={false} />
                            <XAxis
                              dataKey="date"
                              tickLine={false}
                              axisLine={false}
                              tickMargin={8}
                              minTickGap={24}
                            />
                            <YAxis tickLine={false} axisLine={false} width={40} />
                            <Tooltip />
                            <Area
                              dataKey="inbound"
                              stroke="var(--chart-2)"
                              fill="var(--chart-2)"
                              fillOpacity={0.18}
                              strokeWidth={2}
                              isAnimationActive={false}
                            />
                            <Area
                              dataKey="outbound"
                              stroke="var(--chart-5)"
                              fill="var(--chart-5)"
                              fillOpacity={0.18}
                              strokeWidth={2}
                              isAnimationActive={false}
                            />
                          </AreaChart>
                        </ResponsiveContainer>
                      </div>
                    ) : (
                      <EmptyState
                        title="No movements in this window"
                        guidance="Widen the date range or record stock activity to see the trend."
                      />
                    )}
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader>
                    <CardTitle>Stock by warehouse</CardTitle>
                    <CardDescription>Estimated value and on-hand per location.</CardDescription>
                  </CardHeader>
                  <CardContent className="flex flex-col gap-4">
                    {summary.warehouse_breakdown.length === 0 ? (
                      <EmptyState
                        title="No warehouses yet"
                        guidance="Add a warehouse to break stock down by location."
                        action={
                          <Button asChild size="sm" variant="outline">
                            <Link to="/app/warehouses">Add a warehouse</Link>
                          </Button>
                        }
                      />
                    ) : (
                      <>
                        <div
                          className="h-40"
                          role="img"
                          aria-label="Estimated stock value per warehouse"
                        >
                          <ResponsiveContainer width="100%" height="100%">
                            <BarChart data={breakdownData} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
                              <CartesianGrid strokeDasharray="3 3" vertical={false} />
                              <XAxis dataKey="code" tickLine={false} axisLine={false} tickMargin={8} />
                              <YAxis tickLine={false} axisLine={false} width={48} />
                              <Tooltip />
                              <Bar dataKey="value" fill="var(--chart-1)" isAnimationActive={false} />
                            </BarChart>
                          </ResponsiveContainer>
                        </div>
                        <table className="text-sm w-full">
                          <thead>
                            <tr className="text-muted-foreground text-left text-xs">
                              <th className="py-2 pr-4 font-medium">Warehouse</th>
                              <th className="py-2 pr-4 font-medium">SKUs with stock</th>
                              <th className="py-2 pr-4 font-medium">On hand</th>
                              <th className="py-2 font-medium">Estimated value</th>
                            </tr>
                          </thead>
                          <tbody>
                            {summary.warehouse_breakdown.map((item) => (
                              <tr key={item.warehouse_id} className="border-t">
                                <td className="py-2 pr-4">{item.code}</td>
                                <td className="py-2 pr-4 tabular-nums">{item.sku_count_with_stock}</td>
                                <td className="py-2 pr-4">{formatOnHand(item.on_hand_by_unit)}</td>
                                <td className="py-2 tabular-nums">
                                  {summary.estimated_stock_value.currency}{' '}
                                  {formatQuantity(item.estimated_value)}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </>
                    )}
                  </CardContent>
                </Card>
              </div>

              <Card>
                <CardHeader>
                  <CardTitle>Recent movements</CardTitle>
                  <CardDescription>The latest 10 movements in the selected window.</CardDescription>
                </CardHeader>
                <CardContent>
                  <DataTable
                    columns={movementColumns}
                    data={summary.recent_movements}
                    empty={
                      <EmptyState
                        title="No movements in this window"
                        guidance="Widen the date range or record stock activity."
                      />
                    }
                  />
                </CardContent>
              </Card>
            </>
          )}
        </>
      )}
    </div>
  )
}
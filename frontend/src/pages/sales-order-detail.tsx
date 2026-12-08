import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createColumnHelper } from '@tanstack/react-table'
import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import { DataTable, TABLE_FEATURES } from '@/components/data-table'
import { FormError } from '@/components/form-error'
import { NoPermission } from '@/components/no-permission'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { ConfirmDialog } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select-native'
import { Skeleton } from '@/components/ui/skeleton'
import { useToast } from '@/components/ui/toast'
import { useShell } from '@/layouts/app-shell'
import { listWarehouses } from '@/lib/catalog-api'
import { formatDate } from '@/lib/catalog-utils'
import { describeApiError } from '@/lib/error-messages'
import { compareQuantities, formatQuantity } from '@/lib/inventory-utils'
import {
  cancelSalesOrder,
  confirmSalesOrder,
  fulfillSalesOrder,
  getSalesOrder,
} from '@/lib/orders-api'
import { canFulfillOrders, canWriteSalesOrders } from '@/lib/permissions'
import type { SalesOrderLine } from '@/types/api'

const columnHelper = createColumnHelper<typeof TABLE_FEATURES, SalesOrderLine>()

// Positive fulfill quantity, at most 6 decimal places (NUMERIC(18,6)).
const POSITIVE_QUANTITY = /^\d+(\.\d{1,6})?$/

interface FulfillReview {
  warehouse_id: string
  lines: { variant_id: string; sku: string; quantity: string }[]
}

/**
 * Sales order detail: lines with ordered/fulfilled/outstanding, the
 * confirm/cancel lifecycle, and the fulfillment flow. Every consequential
 * post goes through a confirmation dialog and refetches after success —
 * no optimistic updates for stock/order mutations.
 */
export function SalesOrderDetailPage() {
  const { organizationId, role } = useShell()
  const canWrite = canWriteSalesOrders(role)
  const canFulfill = canFulfillOrders(role)
  const queryClient = useQueryClient()
  const toast = useToast()
  const { orderId } = useParams()

  const orderQuery = useQuery({
    enabled: Boolean(orderId),
    queryKey: ['org', organizationId, 'sales-orders', 'detail', orderId],
    queryFn: () => getSalesOrder(orderId!),
  })
  const order = orderQuery.data

  const fulfillableStatus =
    order?.status === 'confirmed' || order?.status === 'partially_fulfilled'
  const warehousesQuery = useQuery({
    enabled: Boolean(fulfillableStatus),
    queryKey: ['org', organizationId, 'warehouses', 'active'],
    queryFn: () => listWarehouses({ status: 'active', limit: 100 }),
  })
  const warehouses = warehousesQuery.data?.items ?? []

  // --- lifecycle actions (confirm / cancel) ---
  const [confirming, setConfirming] = useState<'confirm' | 'cancel' | null>(null)
  const [actionBusy, setActionBusy] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)

  // --- fulfill flow ---
  const [warehouseId, setWarehouseId] = useState('')
  const [quantities, setQuantities] = useState<Record<string, string>>({})
  const [review, setReview] = useState<FulfillReview | null>(null)
  const [fulfillBusy, setFulfillBusy] = useState(false)
  const [fulfillError, setFulfillError] = useState<string | null>(null)

  if (orderQuery.isPending) {
    return (
      <div className="flex flex-col gap-4">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-48 w-full" />
      </div>
    )
  }
  if (orderQuery.isError || !order) {
    return <p className="text-destructive text-sm">Failed to load the sales order.</p>
  }

  const invalidateOrder = async (): Promise<void> => {
    await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'sales-orders'] })
  }

  const onLifecycle = async (): Promise<void> => {
    if (!confirming) {
      return
    }
    setActionBusy(true)
    setActionError(null)
    try {
      if (confirming === 'confirm') {
        await confirmSalesOrder(order.id)
        toast.success('Sales order confirmed.')
      } else {
        await cancelSalesOrder(order.id)
        toast.success('Sales order cancelled.')
      }
      await invalidateOrder()
      setConfirming(null)
    } catch (err) {
      setActionError(describeApiError(err))
    } finally {
      setActionBusy(false)
    }
  }

  const fulfillableLines = order.lines.filter(
    (line) => compareQuantities(line.outstanding_quantity, '0') > 0,
  )

  const onReviewFulfill = (): void => {
    setFulfillError(null)
    if (!warehouseId) {
      setFulfillError('Select a warehouse.')
      return
    }
    const lines = fulfillableLines
      .filter((line) => {
        const raw = (quantities[line.id] ?? '').trim()
        return raw !== '' && POSITIVE_QUANTITY.test(raw) && Number(raw) > 0
      })
      .map((line) => ({
        variant_id: line.variant_id,
        sku: line.sku,
        quantity: (quantities[line.id] ?? '').trim(),
      }))
    if (lines.length === 0) {
      setFulfillError('Enter at least one positive quantity to fulfill.')
      return
    }
    setReview({ warehouse_id: warehouseId, lines })
  }

  const onConfirmFulfill = async (): Promise<void> => {
    if (!review) {
      return
    }
    setFulfillBusy(true)
    setFulfillError(null)
    try {
      await fulfillSalesOrder(
        order.id,
        {
          warehouse_id: review.warehouse_id,
          lines: review.lines.map((line) => ({
            variant_id: line.variant_id,
            quantity: line.quantity,
          })),
        },
        crypto.randomUUID(),
      )
      await invalidateOrder()
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'levels'] })
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'movements'] })
      toast.success('Fulfillment posted.')
      setReview(null)
      setQuantities({})
      setWarehouseId('')
    } catch (err) {
      setFulfillError(describeApiError(err))
    } finally {
      setFulfillBusy(false)
    }
  }

  const warehouseLabel = (id: string): string => {
    const warehouse = warehouses.find((entry) => entry.id === id)
    return warehouse ? `${warehouse.code} — ${warehouse.name}` : id
  }

  const columns = columnHelper.columns([
    columnHelper.accessor('sku', { header: 'SKU' }),
    columnHelper.accessor('ordered_quantity', {
      header: 'Ordered',
      cell: (info) => formatQuantity(info.getValue()),
    }),
    columnHelper.accessor('unit_price', {
      header: 'Unit price',
      cell: (info) => formatQuantity(info.getValue()),
    }),
    columnHelper.accessor('fulfilled_quantity', {
      header: 'Fulfilled',
      cell: (info) => formatQuantity(info.getValue()),
    }),
    columnHelper.accessor('outstanding_quantity', {
      header: 'Outstanding',
      cell: (info) => formatQuantity(info.getValue()),
    }),
  ])

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">{order.customer_name}</h1>
          <p className="text-muted-foreground text-sm">
            {order.reference ? `Ref ${order.reference} · ` : ''}Created {formatDate(order.created_at)}{' '}
            · <StatusBadge status={order.status} />
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" asChild>
            <Link to="/app/sales-orders">Back</Link>
          </Button>
          {canWrite && order.status === 'draft' && (
            <Button onClick={() => setConfirming('confirm')}>Confirm</Button>
          )}
          {canWrite && (order.status === 'draft' || order.status === 'confirmed') && (
            <Button variant="outline" onClick={() => setConfirming('cancel')}>
              Cancel order
            </Button>
          )}
        </div>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Lines</CardTitle>
          <CardDescription>
            Unit prices are snapshots captured at creation — later catalog price changes do not
            alter this order.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <DataTable columns={columns} data={order.lines} />
        </CardContent>
      </Card>

      {fulfillableStatus && canFulfill && (
        <Card>
          <CardHeader>
            <CardTitle>Fulfill</CardTitle>
            <CardDescription>
              Each posting carries a fresh idempotency key; quantities are capped at each
              line&apos;s outstanding amount. Fulfilling deducts stock atomically — insufficient
              stock rejects the whole posting.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <div className="flex flex-col gap-2">
              <Label htmlFor="fulfill-warehouse">Warehouse *</Label>
              <Select
                id="fulfill-warehouse"
                value={warehouseId}
                onChange={(event) => setWarehouseId(event.target.value)}
              >
                <option value="">Select a warehouse…</option>
                {warehouses.map((warehouse) => (
                  <option key={warehouse.id} value={warehouse.id}>
                    {warehouse.code} — {warehouse.name}
                  </option>
                ))}
              </Select>
            </div>
            <div className="flex flex-col gap-2">
              {fulfillableLines.map((line) => (
                <div key={line.id} className="grid grid-cols-3 items-center gap-3 rounded-lg border p-3">
                  <span className="text-sm font-medium">{line.sku}</span>
                  <span className="text-muted-foreground text-sm">
                    Outstanding {formatQuantity(line.outstanding_quantity)}
                  </span>
                  <Input
                    aria-label={`Fulfill quantity for ${line.sku}`}
                    inputMode="decimal"
                    placeholder={`up to ${formatQuantity(line.outstanding_quantity)}`}
                    value={quantities[line.id] ?? ''}
                    onChange={(event) =>
                      setQuantities((previous) => ({ ...previous, [line.id]: event.target.value }))
                    }
                  />
                </div>
              ))}
            </div>
            <FormError message={fulfillError} />
            <Button className="self-start" onClick={onReviewFulfill}>
              Review fulfillment
            </Button>
          </CardContent>
        </Card>
      )}
      {fulfillableStatus && !canFulfill && <NoPermission action="fulfill sales orders" />}

      <ConfirmDialog
        open={confirming !== null}
        title={confirming === 'confirm' ? 'Confirm this sales order?' : 'Cancel this sales order?'}
        description={
          confirming === 'confirm'
            ? 'The order becomes fulfillable. It can still be cancelled until a fulfillment is posted.'
            : 'The order is withdrawn. This is allowed only while no fulfillment has been posted against it.'
        }
        confirmLabel={confirming === 'confirm' ? 'Confirm order' : 'Cancel order'}
        destructive={confirming === 'cancel'}
        busy={actionBusy}
        onConfirm={() => void onLifecycle()}
        onOpenChange={(open) => {
          if (!open) {
            setConfirming(null)
            setActionError(null)
          }
        }}
      >
        {actionError && (
          <div className="px-6 py-2">
            <FormError message={actionError} />
          </div>
        )}
      </ConfirmDialog>

      <ConfirmDialog
        open={review !== null}
        title="Post this fulfillment?"
        description="Fulfillment quantities deduct stock atomically — either every line is recorded or nothing is."
        confirmLabel="Confirm fulfillment"
        busy={fulfillBusy}
        onConfirm={() => void onConfirmFulfill()}
        onOpenChange={(open) => {
          if (!open) {
            setReview(null)
            setFulfillError(null)
          }
        }}
      >
        {review && (
          <div className="flex flex-col gap-3 px-6 py-4 text-sm">
            <p>
              <strong>Warehouse:</strong> {warehouseLabel(review.warehouse_id)}
            </p>
            <ul className="flex flex-col gap-1">
              {review.lines.map((line) => (
                <li key={line.variant_id} className="grid grid-cols-2 gap-2 rounded-md border px-3 py-2">
                  <span>{line.sku}</span>
                  <span className="text-right font-medium">{line.quantity}</span>
                </li>
              ))}
            </ul>
            <FormError message={fulfillError} />
          </div>
        )}
      </ConfirmDialog>
    </div>
  )
}
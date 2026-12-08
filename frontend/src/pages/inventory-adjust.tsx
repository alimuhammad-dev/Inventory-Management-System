import { zodResolver } from '@hookform/resolvers/zod'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Minus, Plus } from 'lucide-react'
import { useState } from 'react'
import { useFieldArray, useForm } from 'react-hook-form'
import type { UseFormReturn } from 'react-hook-form'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { z } from 'zod'

import { FormError } from '@/components/form-error'
import { NoPermission } from '@/components/no-permission'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { ConfirmDialog } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select-native'
import { useToast } from '@/components/ui/toast'
import { useShell } from '@/layouts/app-shell'
import { getProduct, listProducts, listWarehouses } from '@/lib/catalog-api'
import { createAdjustment } from '@/lib/inventory-api'
import { describeApiError } from '@/lib/error-messages'
import { canWriteStock } from '@/lib/permissions'
import type { ProductDetail, Product, Warehouse } from '@/types/api'

const REASONS = [
  { value: 'opening_balance', label: 'Opening balance' },
  { value: 'correction', label: 'Correction' },
  { value: 'damage', label: 'Damage' },
  { value: 'shrinkage', label: 'Shrinkage' },
  { value: 'found', label: 'Found stock' },
]

// Signed, non-zero, at most 6 decimal places (matches NUMERIC(18,6) exactly).
const quantitySchema = z
  .string()
  .min(1, 'Quantity is required')
  .regex(/^[+-]?\d+(\.\d{1,6})?$/, 'Enter a number with up to 6 decimal places')
  .refine((value) => Number(value) !== 0, 'Quantity must not be zero')

const lineSchema = z.object({
  product_id: z.string().min(1, 'Product is required'),
  variant_id: z.string().min(1, 'Variant is required'),
  warehouse_id: z.string().min(1, 'Warehouse is required'),
  quantity: quantitySchema,
})

const adjustmentSchema = z.object({
  reason: z.string().min(1, 'Reason is required'),
  reference: z.string().max(200, 'Reference must be at most 200 characters'),
  lines: z.array(lineSchema).min(1, 'Add at least one line'),
})

type AdjustmentFormValues = z.infer<typeof adjustmentSchema>

const EMPTY_LINE: AdjustmentFormValues['lines'][number] = {
  product_id: '',
  variant_id: '',
  warehouse_id: '',
  quantity: '',
}

function AdjustmentLineFields({
  form,
  index,
  products,
  warehouses,
  onRemove,
  canRemove,
}: {
  form: UseFormReturn<AdjustmentFormValues>
  index: number
  products: Product[]
  warehouses: Warehouse[]
  onRemove: () => void
  canRemove: boolean
}) {
  const { organizationId } = useShell()
  const productId = form.watch(`lines.${index}.product_id`)
  const variantId = form.watch(`lines.${index}.variant_id`)
  const detailQuery = useQuery({
    enabled: Boolean(productId),
    queryKey: ['org', organizationId, 'products', 'detail', productId],
    queryFn: () => getProduct(productId!),
  })
  const variants = detailQuery.data?.variants ?? []
  const errors = form.formState.errors.lines?.[index]

  return (
    <div className="grid gap-3 rounded-lg border p-3 lg:grid-cols-5">
      <div className="flex flex-col gap-2">
        <Label htmlFor={`adjust-line-${index}-product`}>Product *</Label>
        {/* Controlled: a prefilled value can arrive before the picker query
            loads, and a native select clamps to "" until its option exists. */}
        <Select
          id={`adjust-line-${index}-product`}
          aria-invalid={errors?.product_id ? true : undefined}
          value={productId}
          onChange={(event) => {
            form.setValue(`lines.${index}.product_id`, event.target.value, { shouldValidate: true })
            form.setValue(`lines.${index}.variant_id`, '')
          }}
        >
          <option value="">Select a product…</option>
          {products.map((product) => (
            <option key={product.id} value={product.id}>
              {product.name}
            </option>
          ))}
        </Select>
        {errors?.product_id && <p className="text-destructive text-sm">{errors.product_id.message}</p>}
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor={`adjust-line-${index}-variant`}>Variant *</Label>
        <Select
          id={`adjust-line-${index}-variant`}
          disabled={!productId}
          aria-invalid={errors?.variant_id ? true : undefined}
          value={variantId}
          onChange={(event) =>
            form.setValue(`lines.${index}.variant_id`, event.target.value, { shouldValidate: true })
          }
        >
          <option value="">{productId ? 'Select a variant…' : 'Select a product first…'}</option>
          {variants.map((variant) => (
            <option key={variant.id} value={variant.id}>
              {variant.sku}
            </option>
          ))}
        </Select>
        {errors?.variant_id && <p className="text-destructive text-sm">{errors.variant_id.message}</p>}
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor={`adjust-line-${index}-warehouse`}>Warehouse *</Label>
        <Select
          id={`adjust-line-${index}-warehouse`}
          aria-invalid={errors?.warehouse_id ? true : undefined}
          {...form.register(`lines.${index}.warehouse_id`)}
        >
          <option value="">Select a warehouse…</option>
          {warehouses.map((warehouse) => (
            <option key={warehouse.id} value={warehouse.id}>
              {warehouse.code} — {warehouse.name}
            </option>
          ))}
        </Select>
        {errors?.warehouse_id && <p className="text-destructive text-sm">{errors.warehouse_id.message}</p>}
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor={`adjust-line-${index}-quantity`}>Quantity *</Label>
        <Input
          id={`adjust-line-${index}-quantity`}
          inputMode="decimal"
          placeholder="e.g. 10 or -3"
          aria-invalid={errors?.quantity ? true : undefined}
          {...form.register(`lines.${index}.quantity`)}
        />
        {errors?.quantity && <p className="text-destructive text-sm">{errors.quantity.message}</p>}
      </div>
      <div className="flex items-end">
        <Button
          type="button"
          variant="outline"
          size="icon"
          aria-label={`Remove line ${index + 1}`}
          onClick={onRemove}
          disabled={!canRemove}
        >
          <Minus className="size-4" aria-hidden="true" />
        </Button>
      </div>
    </div>
  )
}

/**
 * Multi-line stock adjustment with a review/confirm step. Each confirmed
 * submission carries a fresh client-generated Idempotency-Key (design D2);
 * a failed submission records nothing, so retrying with a new key is safe.
 */
export function InventoryAdjustPage() {
  const { organizationId, role } = useShell()
  const canWrite = canWriteStock(role)
  const navigate = useNavigate()
  const toast = useToast()
  const queryClient = useQueryClient()
  const [searchParams] = useSearchParams()

  const [review, setReview] = useState<AdjustmentFormValues | null>(null)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const form = useForm<AdjustmentFormValues>({
    resolver: zodResolver(adjustmentSchema),
    defaultValues: {
      reason: 'opening_balance',
      reference: '',
      lines: [
        {
          product_id: searchParams.get('product') ?? '',
          variant_id: searchParams.get('variant') ?? '',
          warehouse_id: '',
          quantity: '',
        },
      ],
    },
  })
  const { fields, append, remove } = useFieldArray({ control: form.control, name: 'lines' })

  const productsQuery = useQuery({
    queryKey: ['org', organizationId, 'products', 'picker'],
    queryFn: () => listProducts({ limit: 100 }),
  })
  const warehousesQuery = useQuery({
    queryKey: ['org', organizationId, 'warehouses', 'active'],
    queryFn: () => listWarehouses({ status: 'active', limit: 100 }),
  })
  const products = productsQuery.data?.items ?? []
  const warehouses = warehousesQuery.data?.items ?? []

  if (!canWrite) {
    return (
      <div className="flex flex-col gap-4">
        <h1 className="text-2xl font-semibold tracking-tight">New adjustment</h1>
        <NoPermission action="post stock adjustments" />
      </div>
    )
  }

  const onReview = form.handleSubmit((values) => {
    setSubmitError(null)
    setReview(values)
  })

  const skuOf = (productId: string, variantId: string): string => {
    const detail = queryClient.getQueryData<ProductDetail>([
      'org',
      organizationId,
      'products',
      'detail',
      productId,
    ])
    return detail?.variants.find((variant) => variant.id === variantId)?.sku ?? '—'
  }

  const warehouseLabel = (warehouseId: string): string => {
    const warehouse = warehouses.find((entry) => entry.id === warehouseId)
    return warehouse ? `${warehouse.code} — ${warehouse.name}` : warehouseId
  }

  const onConfirm = async (): Promise<void> => {
    if (!review) {
      return
    }
    setBusy(true)
    setSubmitError(null)
    try {
      await createAdjustment(
        {
          reason: review.reason,
          reference: review.reference || null,
          lines: review.lines.map((line) => ({
            variant_id: line.variant_id,
            warehouse_id: line.warehouse_id,
            quantity: line.quantity,
          })),
        },
        crypto.randomUUID(),
      )
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'levels'] })
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'movements'] })
      toast.success('Adjustment posted.')
      setReview(null)
      navigate('/app/inventory')
    } catch (err) {
      setSubmitError(describeApiError(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center justify-between gap-4">
        <h1 className="text-2xl font-semibold tracking-tight">New adjustment</h1>
        <Button variant="outline" asChild>
          <Link to="/app/inventory">Back to inventory</Link>
        </Button>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Stock adjustment</CardTitle>
          <CardDescription>
            Adjustments are immutable and audited. Quantities are signed deltas — positive adds
            stock, negative removes it. Opening balances are adjustments with reason
            &quot;opening_balance&quot;.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={onReview} className="flex flex-col gap-4" noValidate>
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="flex flex-col gap-2">
                <Label htmlFor="adjust-reason">Reason *</Label>
                <Select id="adjust-reason" {...form.register('reason')}>
                  {REASONS.map((reason) => (
                    <option key={reason.value} value={reason.value}>
                      {reason.label}
                    </option>
                  ))}
                </Select>
              </div>
              <div className="flex flex-col gap-2">
                <Label htmlFor="adjust-reference">Reference</Label>
                <Input
                  id="adjust-reference"
                  placeholder="e.g. count sheet #42"
                  aria-invalid={form.formState.errors.reference ? true : undefined}
                  {...form.register('reference')}
                />
                {form.formState.errors.reference && (
                  <p className="text-destructive text-sm">{form.formState.errors.reference.message}</p>
                )}
              </div>
            </div>

            {fields.map((field, index) => (
              <AdjustmentLineFields
                key={field.id}
                form={form}
                index={index}
                products={products}
                warehouses={warehouses}
                onRemove={() => remove(index)}
                canRemove={fields.length > 1}
              />
            ))}

            <Button
              type="button"
              variant="outline"
              className="self-start"
              onClick={() => append(EMPTY_LINE)}
            >
              <Plus className="size-4" aria-hidden="true" />
              Add line
            </Button>

            <div className="flex justify-end gap-2">
              <Button type="button" variant="outline" asChild>
                <Link to="/app/inventory">Cancel</Link>
              </Button>
              <Button type="submit" disabled={form.formState.isSubmitting}>
                Review adjustment
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      <ConfirmDialog
        open={review !== null}
        title="Post this adjustment?"
        description="Stock changes are applied atomically — either every line is recorded or nothing is."
        confirmLabel="Confirm adjustment"
        busy={busy}
        onConfirm={() => void onConfirm()}
        onOpenChange={(open) => {
          if (!open) {
            setReview(null)
            setSubmitError(null)
          }
        }}
      >
        {review && (
          <div className="flex flex-col gap-3 px-6 py-4 text-sm">
            <p>
              <strong>Reason:</strong>{' '}
              {REASONS.find((reason) => reason.value === review.reason)?.label ?? review.reason}
              {review.reference ? (
                <>
                  {' · '}
                  <strong>Reference:</strong> {review.reference}
                </>
              ) : null}
            </p>
            <ul className="flex flex-col gap-1">
              {review.lines.map((line, index) => (
                <li key={index} className="grid grid-cols-3 gap-2 rounded-md border px-3 py-2">
                  <span>{skuOf(line.product_id, line.variant_id)}</span>
                  <span>{warehouseLabel(line.warehouse_id)}</span>
                  <span className="text-right font-medium">{line.quantity}</span>
                </li>
              ))}
            </ul>
            <FormError message={submitError} />
          </div>
        )}
      </ConfirmDialog>
    </div>
  )
}
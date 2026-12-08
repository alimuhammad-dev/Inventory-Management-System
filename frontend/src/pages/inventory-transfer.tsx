import { zodResolver } from '@hookform/resolvers/zod'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Minus, Plus } from 'lucide-react'
import { useState } from 'react'
import { useFieldArray, useForm } from 'react-hook-form'
import type { UseFormReturn } from 'react-hook-form'
import { Link, useNavigate } from 'react-router-dom'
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
import { createTransfer } from '@/lib/inventory-api'
import { describeApiError } from '@/lib/error-messages'
import { canWriteStock } from '@/lib/permissions'
import type { Product, ProductDetail } from '@/types/api'

// Positive, at most 6 decimal places (matches NUMERIC(18,6) exactly).
const quantitySchema = z
  .string()
  .min(1, 'Quantity is required')
  .regex(/^\d+(\.\d{1,6})?$/, 'Enter a positive number with up to 6 decimal places')
  .refine((value) => Number(value) !== 0, 'Quantity must be greater than zero')

const lineSchema = z.object({
  product_id: z.string().min(1, 'Product is required'),
  variant_id: z.string().min(1, 'Variant is required'),
  quantity: quantitySchema,
})

const transferSchema = z
  .object({
    source_warehouse_id: z.string().min(1, 'Source warehouse is required'),
    destination_warehouse_id: z.string().min(1, 'Destination warehouse is required'),
    lines: z.array(lineSchema).min(1, 'Add at least one line'),
  })
  .refine((values) => values.source_warehouse_id !== values.destination_warehouse_id, {
    message: 'Destination must differ from the source warehouse',
    path: ['destination_warehouse_id'],
  })

type TransferFormValues = z.infer<typeof transferSchema>

const EMPTY_LINE: TransferFormValues['lines'][number] = {
  product_id: '',
  variant_id: '',
  quantity: '',
}

function TransferLineFields({
  form,
  index,
  products,
  onRemove,
  canRemove,
}: {
  form: UseFormReturn<TransferFormValues>
  index: number
  products: Product[]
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
    <div className="grid gap-3 rounded-lg border p-3 lg:grid-cols-4">
      <div className="flex flex-col gap-2">
        <Label htmlFor={`transfer-line-${index}-product`}>Product *</Label>
        {/* Controlled so a value set before the picker query loads survives
            the options arriving late (native selects clamp to ""). */}
        <Select
          id={`transfer-line-${index}-product`}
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
        <Label htmlFor={`transfer-line-${index}-variant`}>Variant *</Label>
        <Select
          id={`transfer-line-${index}-variant`}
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
        <Label htmlFor={`transfer-line-${index}-quantity`}>Quantity *</Label>
        <Input
          id={`transfer-line-${index}-quantity`}
          inputMode="decimal"
          placeholder="e.g. 4"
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
 * Multi-line warehouse transfer with a review/confirm step. Any insufficient
 * line rejects the whole transfer (nothing changes); each confirmed submission
 * carries a fresh client-generated Idempotency-Key (design D2).
 */
export function InventoryTransferPage() {
  const { organizationId, role } = useShell()
  const canWrite = canWriteStock(role)
  const navigate = useNavigate()
  const toast = useToast()
  const queryClient = useQueryClient()

  const [review, setReview] = useState<TransferFormValues | null>(null)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const form = useForm<TransferFormValues>({
    resolver: zodResolver(transferSchema),
    defaultValues: {
      source_warehouse_id: '',
      destination_warehouse_id: '',
      lines: [EMPTY_LINE],
    },
  })
  const { fields, append, remove } = useFieldArray({ control: form.control, name: 'lines' })

  const warehousesQuery = useQuery({
    queryKey: ['org', organizationId, 'warehouses', 'active'],
    queryFn: () => listWarehouses({ status: 'active', limit: 100 }),
  })
  const productsQuery = useQuery({
    queryKey: ['org', organizationId, 'products', 'picker'],
    queryFn: () => listProducts({ limit: 100 }),
  })
  const warehouses = warehousesQuery.data?.items ?? []
  const products = productsQuery.data?.items ?? []

  if (!canWrite) {
    return (
      <div className="flex flex-col gap-4">
        <h1 className="text-2xl font-semibold tracking-tight">New transfer</h1>
        <NoPermission action="transfer stock between warehouses" />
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
      await createTransfer(
        {
          source_warehouse_id: review.source_warehouse_id,
          destination_warehouse_id: review.destination_warehouse_id,
          lines: review.lines.map((line) => ({
            variant_id: line.variant_id,
            quantity: line.quantity,
          })),
        },
        crypto.randomUUID(),
      )
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'levels'] })
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'movements'] })
      toast.success('Transfer posted.')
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
        <h1 className="text-2xl font-semibold tracking-tight">New transfer</h1>
        <Button variant="outline" asChild>
          <Link to="/app/inventory">Back to inventory</Link>
        </Button>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Transfer stock</CardTitle>
          <CardDescription>
            Moves stock between warehouses atomically — any line that exceeds the available stock
            rejects the whole transfer and nothing changes.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={onReview} className="flex flex-col gap-4" noValidate>
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="flex flex-col gap-2">
                <Label htmlFor="transfer-source">Source warehouse *</Label>
                <Select
                  id="transfer-source"
                  aria-invalid={form.formState.errors.source_warehouse_id ? true : undefined}
                  {...form.register('source_warehouse_id')}
                >
                  <option value="">Select a warehouse…</option>
                  {warehouses.map((warehouse) => (
                    <option key={warehouse.id} value={warehouse.id}>
                      {warehouse.code} — {warehouse.name}
                    </option>
                  ))}
                </Select>
                {form.formState.errors.source_warehouse_id && (
                  <p className="text-destructive text-sm">
                    {form.formState.errors.source_warehouse_id.message}
                  </p>
                )}
              </div>
              <div className="flex flex-col gap-2">
                <Label htmlFor="transfer-destination">Destination warehouse *</Label>
                <Select
                  id="transfer-destination"
                  aria-invalid={form.formState.errors.destination_warehouse_id ? true : undefined}
                  {...form.register('destination_warehouse_id')}
                >
                  <option value="">Select a warehouse…</option>
                  {warehouses.map((warehouse) => (
                    <option key={warehouse.id} value={warehouse.id}>
                      {warehouse.code} — {warehouse.name}
                    </option>
                  ))}
                </Select>
                {form.formState.errors.destination_warehouse_id && (
                  <p className="text-destructive text-sm">
                    {form.formState.errors.destination_warehouse_id.message}
                  </p>
                )}
              </div>
            </div>

            {fields.map((field, index) => (
              <TransferLineFields
                key={field.id}
                form={form}
                index={index}
                products={products}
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
                Review transfer
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      <ConfirmDialog
        open={review !== null}
        title="Post this transfer?"
        description="Stock leaves the source and arrives at the destination in one atomic operation."
        confirmLabel="Confirm transfer"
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
              <strong>From:</strong> {warehouseLabel(review.source_warehouse_id)}{' · '}
              <strong>To:</strong> {warehouseLabel(review.destination_warehouse_id)}
            </p>
            <ul className="flex flex-col gap-1">
              {review.lines.map((line, index) => (
                <li key={index} className="grid grid-cols-2 gap-2 rounded-md border px-3 py-2">
                  <span>{skuOf(line.product_id, line.variant_id)}</span>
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
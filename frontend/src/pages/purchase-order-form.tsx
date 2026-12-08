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
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select-native'
import { useToast } from '@/components/ui/toast'
import { useShell } from '@/layouts/app-shell'
import { getProduct, listParties, listProducts } from '@/lib/catalog-api'
import { describeApiError } from '@/lib/error-messages'
import { createPurchaseOrder } from '@/lib/orders-api'
import { canWritePurchaseOrders } from '@/lib/permissions'
import type { Product } from '@/types/api'

// Positive, at most 6 decimal places (matches NUMERIC(18,6) exactly).
const quantitySchema = z
  .string()
  .min(1, 'Quantity is required')
  .regex(/^\d+(\.\d{1,6})?$/, 'Enter a positive number with up to 6 decimal places')
  .refine((value) => Number(value) > 0, 'Quantity must be greater than zero')

// Non-negative, at most 4 decimal places (matches NUMERIC(18,4) exactly).
const costSchema = z
  .string()
  .min(1, 'Unit cost is required')
  .regex(/^\d+(\.\d{1,4})?$/, 'Enter a non-negative number with up to 4 decimal places')

const lineSchema = z.object({
  product_id: z.string().min(1, 'Product is required'),
  variant_id: z.string().min(1, 'Variant is required'),
  ordered_quantity: quantitySchema,
  unit_cost: costSchema,
})

const orderSchema = z.object({
  supplier_id: z.string().min(1, 'Supplier is required'),
  reference: z.string().max(200, 'Reference must be at most 200 characters'),
  lines: z.array(lineSchema).min(1, 'Add at least one line'),
})

type OrderFormValues = z.infer<typeof orderSchema>

const EMPTY_LINE: OrderFormValues['lines'][number] = {
  product_id: '',
  variant_id: '',
  ordered_quantity: '',
  unit_cost: '',
}

function OrderLineFields({
  form,
  index,
  products,
  onRemove,
  canRemove,
}: {
  form: UseFormReturn<OrderFormValues>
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
    <div className="grid gap-3 rounded-lg border p-3 lg:grid-cols-5">
      <div className="flex flex-col gap-2">
        <Label htmlFor={`po-line-${index}-product`}>Product *</Label>
        {/* Controlled: a native select clamps to "" until its option exists. */}
        <Select
          id={`po-line-${index}-product`}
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
        <Label htmlFor={`po-line-${index}-variant`}>Variant *</Label>
        <Select
          id={`po-line-${index}-variant`}
          disabled={!productId}
          aria-invalid={errors?.variant_id ? true : undefined}
          value={variantId}
          onChange={(event) => {
            const nextVariantId = event.target.value
            form.setValue(`lines.${index}.variant_id`, nextVariantId, { shouldValidate: true })
            // Prefill the unit cost from the variant's current cost — the
            // snapshot basis captured at creation (spec §5.8.1(7)).
            const variant = variants.find((entry) => entry.id === nextVariantId)
            if (variant && !form.getValues(`lines.${index}.unit_cost`)) {
              form.setValue(`lines.${index}.unit_cost`, variant.cost_price)
            }
          }}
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
        <Label htmlFor={`po-line-${index}-quantity`}>Ordered *</Label>
        <Input
          id={`po-line-${index}-quantity`}
          inputMode="decimal"
          placeholder="e.g. 10"
          aria-invalid={errors?.ordered_quantity ? true : undefined}
          {...form.register(`lines.${index}.ordered_quantity`)}
        />
        {errors?.ordered_quantity && (
          <p className="text-destructive text-sm">{errors.ordered_quantity.message}</p>
        )}
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor={`po-line-${index}-cost`}>Unit cost *</Label>
        <Input
          id={`po-line-${index}-cost`}
          inputMode="decimal"
          placeholder="e.g. 10.50"
          aria-invalid={errors?.unit_cost ? true : undefined}
          {...form.register(`lines.${index}.unit_cost`)}
        />
        {errors?.unit_cost && <p className="text-destructive text-sm">{errors.unit_cost.message}</p>}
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
 * Draft purchase order creation. Drafts change no stock; unit costs are
 * captured as snapshots server-side at creation (spec §5.8.1(7)).
 */
export function PurchaseOrderFormPage() {
  const { organizationId, role } = useShell()
  const canWrite = canWritePurchaseOrders(role)
  const navigate = useNavigate()
  const toast = useToast()
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)

  const form = useForm<OrderFormValues>({
    resolver: zodResolver(orderSchema),
    defaultValues: { supplier_id: '', reference: '', lines: [EMPTY_LINE] },
  })
  const { fields, append, remove } = useFieldArray({ control: form.control, name: 'lines' })

  const suppliersQuery = useQuery({
    queryKey: ['org', organizationId, 'suppliers', 'picker'],
    queryFn: () => listParties('suppliers', { status: 'active', limit: 100 }),
  })
  const productsQuery = useQuery({
    queryKey: ['org', organizationId, 'products', 'picker'],
    queryFn: () => listProducts({ limit: 100 }),
  })
  const suppliers = suppliersQuery.data?.items ?? []
  const products = productsQuery.data?.items ?? []

  if (!canWrite) {
    return (
      <div className="flex flex-col gap-4">
        <h1 className="text-2xl font-semibold tracking-tight">New purchase order</h1>
        <NoPermission action="create purchase orders" />
      </div>
    )
  }

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null)
    try {
      const order = await createPurchaseOrder({
        supplier_id: values.supplier_id,
        reference: values.reference || null,
        lines: values.lines.map((line) => ({
          variant_id: line.variant_id,
          ordered_quantity: line.ordered_quantity,
          unit_cost: line.unit_cost,
        })),
      })
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'purchase-orders'] })
      toast.success('Purchase order created as draft.')
      navigate(`/app/purchase-orders/${order.id}`)
    } catch (err) {
      setError(describeApiError(err))
    }
  })

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center justify-between gap-4">
        <h1 className="text-2xl font-semibold tracking-tight">New purchase order</h1>
        <Button variant="outline" asChild>
          <Link to="/app/purchase-orders">Back to purchase orders</Link>
        </Button>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Draft purchase order</CardTitle>
          <CardDescription>
            Drafts change no stock. Unit costs are snapshots — later catalog cost changes do not
            alter this order.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={onSubmit} className="flex flex-col gap-4" noValidate>
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="flex flex-col gap-2">
                <Label htmlFor="po-supplier">Supplier *</Label>
                <Select
                  id="po-supplier"
                  aria-invalid={form.formState.errors.supplier_id ? true : undefined}
                  {...form.register('supplier_id')}
                >
                  <option value="">Select a supplier…</option>
                  {suppliers.map((supplier) => (
                    <option key={supplier.id} value={supplier.id}>
                      {supplier.name}
                    </option>
                  ))}
                </Select>
                {form.formState.errors.supplier_id && (
                  <p className="text-destructive text-sm">
                    {form.formState.errors.supplier_id.message}
                  </p>
                )}
              </div>
              <div className="flex flex-col gap-2">
                <Label htmlFor="po-reference">Reference</Label>
                <Input
                  id="po-reference"
                  placeholder="e.g. PO-2026-042"
                  aria-invalid={form.formState.errors.reference ? true : undefined}
                  {...form.register('reference')}
                />
                {form.formState.errors.reference && (
                  <p className="text-destructive text-sm">
                    {form.formState.errors.reference.message}
                  </p>
                )}
              </div>
            </div>

            {fields.map((field, index) => (
              <OrderLineFields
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

            <FormError message={error} />
            <div className="flex justify-end gap-2">
              <Button type="button" variant="outline" asChild>
                <Link to="/app/purchase-orders">Cancel</Link>
              </Button>
              <Button type="submit" disabled={form.formState.isSubmitting}>
                Create purchase order
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>
    </div>
  )
}
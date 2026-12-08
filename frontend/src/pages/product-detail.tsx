import { zodResolver } from '@hookform/resolvers/zod'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createColumnHelper } from '@tanstack/react-table'
import { Archive, PackagePlus, Pencil, Plus } from 'lucide-react'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { z } from 'zod'

import { DataTable, TABLE_FEATURES } from '@/components/data-table'
import { FormError } from '@/components/form-error'
import { NoPermission } from '@/components/no-permission'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { ConfirmDialog, FormDialog } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select-native'
import { Skeleton } from '@/components/ui/skeleton'
import { useToast } from '@/components/ui/toast'
import { useShell } from '@/layouts/app-shell'
import {
  addVariant,
  archiveProduct,
  archiveVariant,
  categoryTree,
  getProduct,
  listAttributeDefinitions,
  listUnits,
  updateVariant,
} from '@/lib/catalog-api'
import { categoryNameMap } from '@/lib/catalog-utils'
import { describeApiError } from '@/lib/error-messages'
import { canWriteCatalog, canWriteStock } from '@/lib/permissions'
import type { Unit, Variant } from '@/types/api'

const columnHelper = createColumnHelper<typeof TABLE_FEATURES, Variant>()

const variantSchema = z.object({
  sku: z.string().min(1, 'SKU is required').max(100),
  barcode: z.string().max(100).optional(),
  unit_id: z.string().min(1, 'Unit is required'),
  cost_price: z.string().min(1, 'Cost price is required'),
  sale_price: z.string().min(1, 'Sale price is required'),
})

type VariantFormValues = z.infer<typeof variantSchema>

function VariantEditDialog({
  variant,
  units,
  onDone,
}: {
  variant: Variant
  units: Unit[]
  onDone: () => void
}) {
  const toast = useToast()
  const { organizationId } = useShell()
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const form = useForm<VariantFormValues>({
    resolver: zodResolver(variantSchema),
    defaultValues: {
      sku: variant.sku,
      barcode: variant.barcode ?? '',
      unit_id: variant.unit_id,
      cost_price: variant.cost_price,
      sale_price: variant.sale_price,
    },
  })

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null)
    try {
      await updateVariant(variant.id, {
        sku: values.sku,
        barcode: values.barcode || null,
        unit_id: values.unit_id,
        cost_price: values.cost_price,
        sale_price: values.sale_price,
      })
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'products'] })
      toast.success('Variant updated.')
      onDone()
    } catch (err) {
      setError(describeApiError(err))
    }
  })

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4" noValidate>
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="flex flex-col gap-2">
          <Label htmlFor="edit-variant-sku">SKU *</Label>
          <Input
            id="edit-variant-sku"
            aria-invalid={form.formState.errors.sku ? true : undefined}
            {...form.register('sku')}
          />
          {form.formState.errors.sku && (
            <p className="text-destructive text-sm">{form.formState.errors.sku.message}</p>
          )}
        </div>
        <div className="flex flex-col gap-2">
          <Label htmlFor="edit-variant-barcode">Barcode</Label>
          <Input id="edit-variant-barcode" {...form.register('barcode')} />
        </div>
        <div className="flex flex-col gap-2">
          <Label htmlFor="edit-variant-unit">Unit *</Label>
          <Select
            id="edit-variant-unit"
            aria-invalid={form.formState.errors.unit_id ? true : undefined}
            {...form.register('unit_id')}
          >
            {units.map((unit) => (
              <option key={unit.id} value={unit.id}>
                {unit.code} — {unit.name}
              </option>
            ))}
          </Select>
          {form.formState.errors.unit_id && (
            <p className="text-destructive text-sm">{form.formState.errors.unit_id.message}</p>
          )}
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div className="flex flex-col gap-2">
            <Label htmlFor="edit-variant-cost">Cost price *</Label>
            <Input
              id="edit-variant-cost"
              inputMode="decimal"
              aria-invalid={form.formState.errors.cost_price ? true : undefined}
              {...form.register('cost_price')}
            />
            {form.formState.errors.cost_price && (
              <p className="text-destructive text-sm">{form.formState.errors.cost_price.message}</p>
            )}
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="edit-variant-sale">Sale price *</Label>
            <Input
              id="edit-variant-sale"
              inputMode="decimal"
              aria-invalid={form.formState.errors.sale_price ? true : undefined}
              {...form.register('sale_price')}
            />
            {form.formState.errors.sale_price && (
              <p className="text-destructive text-sm">{form.formState.errors.sale_price.message}</p>
            )}
          </div>
        </div>
      </div>
      <FormError message={error} />
      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" onClick={onDone} disabled={form.formState.isSubmitting}>
          Cancel
        </Button>
        <Button type="submit" disabled={form.formState.isSubmitting}>
          Save variant
        </Button>
      </div>
    </form>
  )
}

function AddVariantForm({ productId, units }: { productId: string; units: Unit[] }) {
  const toast = useToast()
  const { organizationId } = useShell()
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const form = useForm<VariantFormValues>({
    resolver: zodResolver(variantSchema),
    defaultValues: { sku: '', barcode: '', unit_id: '', cost_price: '', sale_price: '' },
  })

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null)
    try {
      await addVariant(productId, {
        sku: values.sku,
        barcode: values.barcode || null,
        unit_id: values.unit_id,
        cost_price: values.cost_price,
        sale_price: values.sale_price,
      })
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'products'] })
      toast.success('Variant added.')
      form.reset()
    } catch (err) {
      setError(describeApiError(err))
    }
  })

  return (
    <form onSubmit={onSubmit} className="grid gap-3 sm:grid-cols-3" noValidate>
      <div className="flex flex-col gap-2">
        <Label htmlFor="add-variant-sku">SKU *</Label>
        <Input
          id="add-variant-sku"
          aria-invalid={form.formState.errors.sku ? true : undefined}
          {...form.register('sku')}
        />
        {form.formState.errors.sku && (
          <p className="text-destructive text-sm">{form.formState.errors.sku.message}</p>
        )}
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor="add-variant-barcode">Barcode</Label>
        <Input id="add-variant-barcode" {...form.register('barcode')} />
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor="add-variant-unit">Unit *</Label>
        <Select
          id="add-variant-unit"
          aria-invalid={form.formState.errors.unit_id ? true : undefined}
          {...form.register('unit_id')}
        >
          <option value="">Select a unit…</option>
          {units.map((unit) => (
            <option key={unit.id} value={unit.id}>
              {unit.code} — {unit.name}
            </option>
          ))}
        </Select>
        {form.formState.errors.unit_id && (
          <p className="text-destructive text-sm">{form.formState.errors.unit_id.message}</p>
        )}
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor="add-variant-cost">Cost price *</Label>
        <Input
          id="add-variant-cost"
          inputMode="decimal"
          aria-invalid={form.formState.errors.cost_price ? true : undefined}
          {...form.register('cost_price')}
        />
        {form.formState.errors.cost_price && (
          <p className="text-destructive text-sm">{form.formState.errors.cost_price.message}</p>
        )}
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor="add-variant-sale">Sale price *</Label>
        <Input
          id="add-variant-sale"
          inputMode="decimal"
          aria-invalid={form.formState.errors.sale_price ? true : undefined}
          {...form.register('sale_price')}
        />
        {form.formState.errors.sale_price && (
          <p className="text-destructive text-sm">{form.formState.errors.sale_price.message}</p>
        )}
      </div>
      <div className="flex items-end">
        <Button type="submit" disabled={form.formState.isSubmitting}>
          <Plus className="size-4" aria-hidden="true" />
          Add variant
        </Button>
      </div>
      <div className="sm:col-span-3">
        <FormError message={error} />
      </div>
    </form>
  )
}

export function ProductDetailPage() {
  const { organizationId, role } = useShell()
  const canWrite = canWriteCatalog(role)
  const canAdjustStock = canWriteStock(role)
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const toast = useToast()
  const { productId } = useParams()

  const [archiveOpen, setArchiveOpen] = useState(false)
  const [archiveBusy, setArchiveBusy] = useState(false)
  const [editingVariant, setEditingVariant] = useState<Variant | null>(null)
  const [archivingVariant, setArchivingVariant] = useState<Variant | null>(null)

  const productQuery = useQuery({
    enabled: Boolean(productId),
    queryKey: ['org', organizationId, 'products', 'detail', productId],
    queryFn: () => getProduct(productId!),
  })
  const product = productQuery.data

  const treeQuery = useQuery({
    queryKey: ['org', organizationId, 'categories-tree'],
    queryFn: () => categoryTree(),
  })
  const unitsQuery = useQuery({
    queryKey: ['org', organizationId, 'units'],
    queryFn: () => listUnits({ limit: 100 }),
  })
  const definitionsQuery = useQuery({
    enabled: Boolean(product?.category_id),
    queryKey: ['org', organizationId, 'attribute-definitions', product?.category_id],
    queryFn: () => listAttributeDefinitions({ category_id: product!.category_id, limit: 100 }),
  })

  if (productQuery.isPending) {
    return (
      <div className="flex flex-col gap-4">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-48 w-full" />
        <Skeleton className="h-48 w-full" />
      </div>
    )
  }
  if (productQuery.isError || !product) {
    return <p className="text-destructive text-sm">Failed to load the product.</p>
  }

  const categoryNames = categoryNameMap(treeQuery.data ?? [])
  const units = unitsQuery.data?.items ?? []
  const unitCode = (unitId: string): string => units.find((unit) => unit.id === unitId)?.code ?? '—'
  const definitions = definitionsQuery.data?.items ?? []
  const labelFor = (key: string): string =>
    definitions.find((definition) => definition.key === key)?.label ?? key

  const onArchiveProduct = async (): Promise<void> => {
    setArchiveBusy(true)
    try {
      await archiveProduct(product.id)
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'products'] })
      toast.success('Product archived.')
      setArchiveOpen(false)
      navigate('/app/products')
    } catch (err) {
      toast.error(describeApiError(err))
    } finally {
      setArchiveBusy(false)
    }
  }

  const onArchiveVariant = async (): Promise<void> => {
    if (!archivingVariant) {
      return
    }
    try {
      await archiveVariant(archivingVariant.id)
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'products'] })
      toast.success('Variant archived.')
      setArchivingVariant(null)
    } catch (err) {
      toast.error(describeApiError(err))
    }
  }

  const columns = columnHelper.columns([
    columnHelper.accessor('sku', { header: 'SKU' }),
    columnHelper.accessor('barcode', {
      header: 'Barcode',
      cell: (info) => info.getValue() ?? '—',
    }),
    columnHelper.accessor('unit_id', {
      header: 'Unit',
      cell: (info) => unitCode(info.getValue()),
    }),
    columnHelper.accessor('cost_price', { header: 'Cost' }),
    columnHelper.accessor('sale_price', { header: 'Sale' }),
    columnHelper.accessor('status', {
      header: 'Status',
      cell: (info) => <StatusBadge status={info.getValue()} />,
    }),
    ...(canWrite || canAdjustStock
      ? [
          columnHelper.display({
            id: 'actions',
            header: 'Actions',
            cell: (info) => {
              const variant = info.row.original
              return (
                <div className="flex gap-1">
                  {canAdjustStock && variant.status === 'active' && (
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={`Adjust stock for ${variant.sku}`}
                      onClick={() =>
                        navigate(
                          `/app/inventory/adjust?product=${product.id}&variant=${variant.id}`,
                        )
                      }
                    >
                      <PackagePlus className="size-4" aria-hidden="true" />
                    </Button>
                  )}
                  {canWrite && (
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={`Edit variant ${variant.sku}`}
                      onClick={() => setEditingVariant(variant)}
                    >
                      <Pencil className="size-4" aria-hidden="true" />
                    </Button>
                  )}
                  {canWrite && variant.status === 'active' && (
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={`Archive variant ${variant.sku}`}
                      onClick={() => setArchivingVariant(variant)}
                    >
                      <Archive className="size-4" aria-hidden="true" />
                    </Button>
                  )}
                </div>
              )
            },
          }),
        ]
      : []),
  ])

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">{product.name}</h1>
          <p className="text-muted-foreground text-sm">
            {categoryNames.get(product.category_id) ?? 'Category'} · <StatusBadge status={product.status} />
          </p>
        </div>
        {canWrite && (
          <div className="flex gap-2">
            <Button variant="outline" asChild>
              <Link to={`/app/products/${product.id}/edit`}>Edit</Link>
            </Button>
            {product.status === 'active' && (
              <Button variant="outline" onClick={() => setArchiveOpen(true)}>
                <Archive className="size-4" aria-hidden="true" />
                Archive
              </Button>
            )}
          </div>
        )}
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Details</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-4 text-sm">
          {product.description && <p>{product.description}</p>}
          {Object.entries(product.attributes ?? {}).length === 0 ? (
            <p className="text-muted-foreground">No attributes.</p>
          ) : (
            <dl className="grid grid-cols-2 gap-4 sm:grid-cols-3">
              {Object.entries(product.attributes ?? {}).map(([key, value]) => (
                <div key={key} className="flex flex-col gap-1">
                  <dt className="text-muted-foreground text-xs font-medium uppercase tracking-wide">
                    {labelFor(key)}
                  </dt>
                  <dd>{typeof value === 'boolean' ? (value ? 'Yes' : 'No') : String(value)}</dd>
                </div>
              ))}
            </dl>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Variants</CardTitle>
          <CardDescription>Each variant is a sellable unit with its own SKU and prices.</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          <DataTable columns={columns} data={product.variants} />
          {canWrite ? (
            product.status === 'active' ? (
              <div className="rounded-lg border border-dashed p-4">
                <p className="pb-3 text-sm font-medium">Add a variant</p>
                <AddVariantForm productId={product.id} units={units} />
              </div>
            ) : null
          ) : (
            <NoPermission action="edit variants" />
          )}
        </CardContent>
      </Card>

      <ConfirmDialog
        open={archiveOpen}
        title="Archive this product?"
        description={
          'The product is soft-archived — history keeps it, but it can no longer be used for new operations.'
        }
        confirmLabel="Archive product"
        destructive
        busy={archiveBusy}
        onConfirm={() => void onArchiveProduct()}
        onOpenChange={setArchiveOpen}
      />

      <FormDialog
        open={editingVariant !== null}
        title="Edit variant"
        onOpenChange={(open) => {
          if (!open) {
            setEditingVariant(null)
          }
        }}
      >
        {editingVariant && (
          <VariantEditDialog
            key={editingVariant.id}
            variant={editingVariant}
            units={units}
            onDone={() => setEditingVariant(null)}
          />
        )}
      </FormDialog>

      <ConfirmDialog
        open={archivingVariant !== null}
        title={archivingVariant ? `Archive variant ${archivingVariant.sku}?` : 'Archive variant?'}
        description={
          'Archiving the last active variant of a product is rejected — a product always keeps at least one.'
        }
        confirmLabel="Archive variant"
        destructive
        onConfirm={() => void onArchiveVariant()}
        onOpenChange={(open) => {
          if (!open) {
            setArchivingVariant(null)
          }
        }}
      />
    </div>
  )
}
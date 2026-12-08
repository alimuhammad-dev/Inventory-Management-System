import { zodResolver } from '@hookform/resolvers/zod'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus, Trash2 } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import { useForm, useFieldArray } from 'react-hook-form'
import type { Resolver } from 'react-hook-form'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { z } from 'zod'

import { FormError } from '@/components/form-error'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select-native'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import { useToast } from '@/components/ui/toast'
import { useShell } from '@/layouts/app-shell'
import {
  categoryTree,
  createProduct,
  getProduct,
  listAttributeDefinitions,
  listUnits,
  updateProduct,
} from '@/lib/catalog-api'
import { flattenTree } from '@/lib/catalog-utils'
import { describeApiError } from '@/lib/error-messages'
import type { AttributeDefinition, ProductDetail } from '@/types/api'

interface VariantFormValues {
  sku: string
  barcode: string
  unit_id: string
  cost_price: string
  sale_price: string
}

interface ProductFormValues {
  category_id: string
  name: string
  description: string
  attributes: Record<string, string | boolean | undefined>
  variants: VariantFormValues[]
}

/** UX-level Zod mirror; the server remains the single rule source (design §2.1.4). */
function buildSchema(definitions: AttributeDefinition[], mode: 'create' | 'edit') {
  const attributeShape: Record<string, z.ZodTypeAny> = {}
  for (const definition of definitions) {
    if (definition.data_type === 'text' || definition.data_type === 'single_select') {
      attributeShape[definition.key] = definition.required
        ? z.string().min(1, `${definition.label} is required`)
        : z.string().optional()
    } else if (definition.data_type === 'number') {
      attributeShape[definition.key] = z.string().optional()
    } else {
      attributeShape[definition.key] = z.boolean().optional()
    }
  }
  return z.object({
    category_id: mode === 'create' ? z.string().min(1, 'Category is required') : z.string().optional(),
    name: z.string().min(1, 'Name is required').max(200),
    description: z.string().max(2000).optional(),
    attributes: z.object(attributeShape).optional(),
    variants:
      mode === 'create'
        ? z
            .array(
              z.object({
                sku: z.string().min(1, 'SKU is required').max(100),
                barcode: z.string().max(100).optional(),
                unit_id: z.string().min(1, 'Unit is required'),
                cost_price: z.string().min(1, 'Cost price is required'),
                sale_price: z.string().min(1, 'Sale price is required'),
              }),
            )
            .min(1, 'At least one variant is required')
        : z.array(z.unknown()).optional(),
  })
}

function toAttributeFormValues(product: ProductDetail): Record<string, string | boolean | undefined> {
  const values: Record<string, string | boolean | undefined> = {}
  for (const [key, value] of Object.entries(product.attributes ?? {})) {
    if (typeof value === 'boolean') {
      values[key] = value
    } else if (typeof value === 'number') {
      values[key] = String(value)
    } else if (value !== null && value !== undefined) {
      values[key] = String(value)
    }
  }
  return values
}

function AttributeField({
  definition,
  form,
}: {
  definition: AttributeDefinition
  form: ReturnType<typeof useForm<ProductFormValues>>
}) {
  const fieldName = `attributes.${definition.key}` as const
  const error = form.formState.errors.attributes?.[definition.key]
  const fieldId = `attribute-${definition.key}`
  const label = (
    <Label htmlFor={fieldId}>
      {definition.label}
      {definition.required ? ' *' : ''}
    </Label>
  )

  return (
    <div className="flex flex-col gap-2">
      {definition.data_type === 'boolean' ? (
        <div className="flex items-center gap-2 pt-6">
          <input
            id={fieldId}
            type="checkbox"
            className="border-input size-4 rounded"
            aria-invalid={error ? true : undefined}
            {...form.register(fieldName)}
          />
          {label}
        </div>
      ) : (
        <>
          {label}
          {definition.data_type === 'single_select' ? (
            <Select
              id={fieldId}
              aria-invalid={error ? true : undefined}
              {...form.register(fieldName)}
            >
              <option value="">—</option>
              {(definition.options ?? []).map((option) => (
                <option key={option} value={option}>
                  {option}
                </option>
              ))}
            </Select>
          ) : (
            <Input
              id={fieldId}
              type={definition.data_type === 'number' ? 'number' : 'text'}
              aria-invalid={error ? true : undefined}
              {...form.register(fieldName)}
            />
          )}
        </>
      )}
      {error && <p className="text-destructive text-sm">{error.message}</p>}
    </div>
  )
}

function ProductFormFields({ mode, product }: { mode: 'create' | 'edit'; product?: ProductDetail }) {
  const { organizationId } = useShell()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const toast = useToast()
  const { productId } = useParams()
  const [error, setError] = useState<string | null>(null)

  const treeQuery = useQuery({
    queryKey: ['org', organizationId, 'categories-tree'],
    queryFn: () => categoryTree(),
  })
  const unitsQuery = useQuery({
    queryKey: ['org', organizationId, 'units'],
    queryFn: () => listUnits({ limit: 100 }),
  })

  // The attribute schema is dynamic (loads with the selected category), but a
  // new resolver identity on every load would re-create the form. Keep one
  // stable resolver that validates against the latest definitions via a ref.
  const definitionsRef = useRef<AttributeDefinition[]>([])
  const resolver = useMemo<Resolver<ProductFormValues>>(
    () =>
      ((values, context, options) =>
        (zodResolver(buildSchema(definitionsRef.current, mode)) as unknown as Resolver<ProductFormValues>)(
          values,
          context,
          options,
        )) as Resolver<ProductFormValues>,
    [mode],
  )

  const form = useForm<ProductFormValues>({
    resolver,
    defaultValues: {
      category_id: product?.category_id ?? '',
      name: product?.name ?? '',
      description: product?.description ?? '',
      attributes: product ? toAttributeFormValues(product) : {},
      variants: [{ sku: '', barcode: '', unit_id: '', cost_price: '', sale_price: '' }],
    },
  })

  const watchedCategoryId = form.watch('category_id')
  const effectiveCategoryId = mode === 'edit' ? product?.category_id : watchedCategoryId

  const definitionsQuery = useQuery({
    enabled: Boolean(effectiveCategoryId),
    queryKey: ['org', organizationId, 'attribute-definitions', effectiveCategoryId],
    queryFn: () => listAttributeDefinitions({ category_id: effectiveCategoryId!, limit: 100 }),
  })
  const definitions = useMemo(
    () => (definitionsQuery.data?.items ?? []).filter((definition) => definition.status === 'active'),
    [definitionsQuery.data],
  )
  definitionsRef.current = definitions

  const variantsArray = useFieldArray({ control: form.control, name: 'variants' })

  const activeCategories = flattenTree(treeQuery.data ?? []).filter(({ node }) => node.status === 'active')
  const units = unitsQuery.data?.items ?? []

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null)
    const attributes: Record<string, unknown> = {}
    for (const definition of definitions) {
      const raw = values.attributes?.[definition.key]
      if (definition.data_type === 'boolean') {
        attributes[definition.key] = Boolean(raw)
      } else if (raw !== undefined && raw !== '') {
        attributes[definition.key] = definition.data_type === 'number' ? Number(raw) : raw
      }
    }
    try {
      if (mode === 'create') {
        const created = await createProduct({
          category_id: values.category_id,
          name: values.name,
          description: values.description || null,
          attributes,
          variants: values.variants.map((variant) => ({
            sku: variant.sku,
            barcode: variant.barcode || null,
            unit_id: variant.unit_id,
            cost_price: variant.cost_price,
            sale_price: variant.sale_price,
          })),
        })
        await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'products'] })
        toast.success('Product created.')
        navigate(`/app/products/${created.id}`)
      } else {
        await updateProduct(productId!, {
          name: values.name,
          description: values.description || null,
          attributes,
        })
        await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'products'] })
        toast.success('Product updated.')
        navigate(`/app/products/${productId}`)
      }
    } catch (err) {
      setError(describeApiError(err))
    }
  })

  return (
    <form onSubmit={onSubmit} className="flex max-w-3xl flex-col gap-6" noValidate>
      <Card>
        <CardHeader>
          <CardTitle>{mode === 'create' ? 'New product' : 'Edit product'}</CardTitle>
          <CardDescription>
            Attributes are validated against the category's definitions. Opening stock is never set here — it
            belongs to a stock adjustment (arrives with the inventory phase).
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {mode === 'create' ? (
            <div className="flex flex-col gap-2">
              <Label htmlFor="product-category">Category *</Label>
              <Select
                id="product-category"
                aria-invalid={form.formState.errors.category_id ? true : undefined}
                {...form.register('category_id')}
              >
                <option value="">Select a category…</option>
                {activeCategories.map(({ node, depth }) => (
                  <option key={node.id} value={node.id}>
                    {'— '.repeat(depth)}
                    {node.name}
                  </option>
                ))}
              </Select>
              {form.formState.errors.category_id && (
                <p className="text-destructive text-sm">{form.formState.errors.category_id.message}</p>
              )}
            </div>
          ) : null}

          <div className="flex flex-col gap-2">
            <Label htmlFor="product-name">Name *</Label>
            <Input
              id="product-name"
              aria-invalid={form.formState.errors.name ? true : undefined}
              {...form.register('name')}
            />
            {form.formState.errors.name && (
              <p className="text-destructive text-sm">{form.formState.errors.name.message}</p>
            )}
          </div>

          <div className="flex flex-col gap-2">
            <Label htmlFor="product-description">Description</Label>
            <Textarea id="product-description" rows={3} {...form.register('description')} />
          </div>

          {definitions.length > 0 && (
            <div className="flex flex-col gap-4">
              <p className="text-muted-foreground text-xs font-medium uppercase tracking-wide">
                Category attributes
              </p>
              {definitions.map((definition) => (
                <AttributeField key={definition.id} definition={definition} form={form} />
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {mode === 'create' && (
        <Card>
          <CardHeader>
            <CardTitle>Variants</CardTitle>
            <CardDescription>
              At least one variant is required. Prices are decimal amounts (e.g. 1499.00).
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            {variantsArray.fields.map((field, index) => (
              <div key={field.id} className="grid gap-3 rounded-lg border p-4 sm:grid-cols-2">
                <div className="flex flex-col gap-2">
                  <Label htmlFor={`variant-sku-${index}`}>SKU *</Label>
                  <Input
                    id={`variant-sku-${index}`}
                    aria-invalid={form.formState.errors.variants?.[index]?.sku ? true : undefined}
                    {...form.register(`variants.${index}.sku` as const)}
                  />
                  {form.formState.errors.variants?.[index]?.sku && (
                    <p className="text-destructive text-sm">
                      {form.formState.errors.variants[index]?.sku?.message}
                    </p>
                  )}
                </div>
                <div className="flex flex-col gap-2">
                  <Label htmlFor={`variant-barcode-${index}`}>Barcode</Label>
                  <Input id={`variant-barcode-${index}`} {...form.register(`variants.${index}.barcode` as const)} />
                </div>
                <div className="flex flex-col gap-2">
                  <Label htmlFor={`variant-unit-${index}`}>Unit *</Label>
                  <Select
                    id={`variant-unit-${index}`}
                    aria-invalid={form.formState.errors.variants?.[index]?.unit_id ? true : undefined}
                    {...form.register(`variants.${index}.unit_id` as const)}
                  >
                    <option value="">Select a unit…</option>
                    {units.map((unit) => (
                      <option key={unit.id} value={unit.id}>
                        {unit.code} — {unit.name}
                      </option>
                    ))}
                  </Select>
                  {form.formState.errors.variants?.[index]?.unit_id && (
                    <p className="text-destructive text-sm">
                      {form.formState.errors.variants[index]?.unit_id?.message}
                    </p>
                  )}
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div className="flex flex-col gap-2">
                    <Label htmlFor={`variant-cost-${index}`}>Cost price *</Label>
                    <Input
                      id={`variant-cost-${index}`}
                      inputMode="decimal"
                      aria-invalid={form.formState.errors.variants?.[index]?.cost_price ? true : undefined}
                      {...form.register(`variants.${index}.cost_price` as const)}
                    />
                    {form.formState.errors.variants?.[index]?.cost_price && (
                      <p className="text-destructive text-sm">
                        {form.formState.errors.variants[index]?.cost_price?.message}
                      </p>
                    )}
                  </div>
                  <div className="flex flex-col gap-2">
                    <Label htmlFor={`variant-sale-${index}`}>Sale price *</Label>
                    <Input
                      id={`variant-sale-${index}`}
                      inputMode="decimal"
                      aria-invalid={form.formState.errors.variants?.[index]?.sale_price ? true : undefined}
                      {...form.register(`variants.${index}.sale_price` as const)}
                    />
                    {form.formState.errors.variants?.[index]?.sale_price && (
                      <p className="text-destructive text-sm">
                        {form.formState.errors.variants[index]?.sale_price?.message}
                      </p>
                    )}
                  </div>
                </div>
                <div className="sm:col-span-2">
                  {variantsArray.fields.length > 1 && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="text-destructive"
                      onClick={() => variantsArray.remove(index)}
                    >
                      <Trash2 className="size-4" aria-hidden="true" />
                      Remove variant
                    </Button>
                  )}
                </div>
              </div>
            ))}
            {form.formState.errors.variants?.message && (
              <p className="text-destructive text-sm">{form.formState.errors.variants.message}</p>
            )}
            <div className="flex items-center gap-3">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() =>
                  variantsArray.append({ sku: '', barcode: '', unit_id: '', cost_price: '', sale_price: '' })
                }
              >
                <Plus className="size-4" aria-hidden="true" />
                Add variant
              </Button>
              {units.length === 0 && (
                <p className="text-muted-foreground text-sm">
                  No units yet — create one under Catalog → Categories (Units section) first.
                </p>
              )}
            </div>
          </CardContent>
        </Card>
      )}

      <FormError message={error} />
      <div className="flex gap-2">
        <Button type="submit" disabled={form.formState.isSubmitting}>
          {mode === 'create' ? 'Create product' : 'Save changes'}
        </Button>
        <Button type="button" variant="outline" asChild>
          <Link to={mode === 'edit' ? `/app/products/${productId}` : '/app/products'}>Cancel</Link>
        </Button>
      </div>
    </form>
  )
}

export function ProductFormPage({ mode }: { mode: 'create' | 'edit' }) {
  const { organizationId } = useShell()
  const { productId } = useParams()

  const productQuery = useQuery({
    enabled: mode === 'edit' && Boolean(productId),
    queryKey: ['org', organizationId, 'products', 'detail', productId],
    queryFn: () => getProduct(productId!),
  })

  if (mode === 'create') {
    return (
      <div className="flex flex-col gap-4">
        <h1 className="text-2xl font-semibold tracking-tight">New product</h1>
        <ProductFormFields mode="create" />
      </div>
    )
  }

  if (productQuery.isPending) {
    return (
      <div className="flex max-w-3xl flex-col gap-4">
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-64 w-full" />
      </div>
    )
  }
  if (productQuery.isError || !productQuery.data) {
    return <p className="text-destructive text-sm">Failed to load the product. Please go back and retry.</p>
  }

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-2xl font-semibold tracking-tight">Edit product</h1>
      <ProductFormFields mode="edit" product={productQuery.data} />
    </div>
  )
}
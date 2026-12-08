import { zodResolver } from '@hookform/resolvers/zod'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createColumnHelper } from '@tanstack/react-table'
import { Archive, Pencil, Plus } from 'lucide-react'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { z } from 'zod'

import { DataTable, TABLE_FEATURES } from '@/components/data-table'
import { EmptyState } from '@/components/empty-state'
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
  archiveAttributeDefinition,
  archiveCategory,
  categoryTree,
  createAttributeDefinition,
  createCategory,
  createUnit,
  listAttributeDefinitions,
  listUnits,
  updateAttributeDefinition,
  updateCategory,
  updateUnit,
} from '@/lib/catalog-api'
import { collectDescendantIds, flattenTree } from '@/lib/catalog-utils'
import { describeApiError } from '@/lib/error-messages'
import { canWriteCatalog } from '@/lib/permissions'
import type { AttributeDefinition, CategoryTreeNode, Unit } from '@/types/api'

// --- schemas (UX-level mirrors; the server remains the rule source) ---

const categoryCreateSchema = z.object({
  name: z.string().min(1, 'Name is required').max(200),
  parent_id: z.string().optional(),
})

const renameSchema = z.object({ name: z.string().min(1, 'Name is required').max(200) })
const moveSchema = z.object({ parent_id: z.string() })

const KEY_PATTERN = /^[a-z0-9]+(_[a-z0-9]+)*$/

const attributeDefCreateSchema = z
  .object({
    key: z.string().regex(KEY_PATTERN, 'Use lowercase snake_case (e.g. ram_gb)').max(100),
    label: z.string().min(1, 'Label is required').max(200),
    data_type: z.enum(['text', 'number', 'boolean', 'single_select']),
    required: z.boolean(),
    options: z.string().optional(),
  })
  .superRefine((values, ctx) => {
    if (values.data_type === 'single_select' && !values.options?.trim()) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['options'],
        message: 'Options are required for single-select (comma-separated)',
      })
    }
  })

const attributeDefEditSchema = z.object({
  label: z.string().min(1, 'Label is required').max(200),
  required: z.boolean(),
  options: z.string().optional(),
})

const unitCreateSchema = z.object({
  code: z.string().min(1, 'Code is required').max(32),
  name: z.string().min(1, 'Name is required').max(100),
  precision: z.string(),
})

const unitEditSchema = z.object({
  name: z.string().min(1, 'Name is required').max(100),
  precision: z.string(),
})

const parseOptions = (raw: string | undefined): string[] | null =>
  raw ? raw.split(',').map((option) => option.trim()).filter(Boolean) : null

function findNode(nodes: CategoryTreeNode[], id: string): CategoryTreeNode | null {
  for (const node of nodes) {
    if (node.id === id) {
      return node
    }
    const found = findNode(node.children, id)
    if (found) {
      return found
    }
  }
  return null
}

// --- forms ---

function CategoryCreateForm({ flatActive }: { flatActive: { node: CategoryTreeNode; depth: number }[] }) {
  const toast = useToast()
  const { organizationId } = useShell()
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const form = useForm<z.infer<typeof categoryCreateSchema>>({
    resolver: zodResolver(categoryCreateSchema),
    defaultValues: { name: '', parent_id: '' },
  })

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null)
    try {
      await createCategory({ name: values.name, parent_id: values.parent_id || null })
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'categories-tree'] })
      toast.success('Category created.')
      form.reset()
    } catch (err) {
      setError(describeApiError(err))
    }
  })

  return (
    <form onSubmit={onSubmit} className="grid gap-3 sm:grid-cols-[1fr_1fr_auto]" noValidate>
      <div className="flex flex-col gap-2">
        <Label htmlFor="new-category-name">Name *</Label>
        <Input
          id="new-category-name"
          aria-invalid={form.formState.errors.name ? true : undefined}
          {...form.register('name')}
        />
        {form.formState.errors.name && (
          <p className="text-destructive text-sm">{form.formState.errors.name.message}</p>
        )}
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor="new-category-parent">Parent</Label>
        <Select id="new-category-parent" {...form.register('parent_id')}>
          <option value="">— Root —</option>
          {flatActive.map(({ node, depth }) => (
            <option key={node.id} value={node.id}>
              {'— '.repeat(depth)}
              {node.name}
            </option>
          ))}
        </Select>
      </div>
      <div className="flex items-end">
        <Button type="submit" disabled={form.formState.isSubmitting}>
          <Plus className="size-4" aria-hidden="true" />
          Create category
        </Button>
      </div>
      <div className="sm:col-span-3">
        <FormError message={error} />
      </div>
    </form>
  )
}

function RenameCategoryDialog({ category, onDone }: { category: CategoryTreeNode; onDone: () => void }) {
  const toast = useToast()
  const { organizationId } = useShell()
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const form = useForm<z.infer<typeof renameSchema>>({
    resolver: zodResolver(renameSchema),
    defaultValues: { name: category.name },
  })

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null)
    try {
      await updateCategory(category.id, { name: values.name })
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'categories-tree'] })
      toast.success('Category renamed.')
      onDone()
    } catch (err) {
      setError(describeApiError(err))
    }
  })

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4" noValidate>
      <div className="flex flex-col gap-2">
        <Label htmlFor="rename-category-name">Name *</Label>
        <Input
          id="rename-category-name"
          aria-invalid={form.formState.errors.name ? true : undefined}
          {...form.register('name')}
        />
        {form.formState.errors.name && (
          <p className="text-destructive text-sm">{form.formState.errors.name.message}</p>
        )}
      </div>
      <FormError message={error} />
      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" onClick={onDone} disabled={form.formState.isSubmitting}>
          Cancel
        </Button>
        <Button type="submit" disabled={form.formState.isSubmitting}>
          Save
        </Button>
      </div>
    </form>
  )
}

function MoveCategoryDialog({
  category,
  tree,
  onDone,
}: {
  category: CategoryTreeNode
  tree: CategoryTreeNode[]
  onDone: () => void
}) {
  const toast = useToast()
  const { organizationId } = useShell()
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const form = useForm<z.infer<typeof moveSchema>>({
    resolver: zodResolver(moveSchema),
    defaultValues: { parent_id: category.parent_id ?? '' },
  })

  // Cycle-safe parent selection: exclude the category itself and all its
  // descendants (a parent can never live inside its own subtree).
  const excluded = collectDescendantIds(category)
  excluded.add(category.id)
  const allowedParents = flattenTree(tree).filter(
    ({ node }) => node.status === 'active' && !excluded.has(node.id),
  )

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null)
    try {
      await updateCategory(category.id, { parent_id: values.parent_id || null })
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'categories-tree'] })
      toast.success('Category moved.')
      onDone()
    } catch (err) {
      setError(describeApiError(err))
    }
  })

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4" noValidate>
      <div className="flex flex-col gap-2">
        <Label htmlFor="move-category-parent">Parent category</Label>
        <Select id="move-category-parent" {...form.register('parent_id')}>
          <option value="">— Root —</option>
          {allowedParents.map(({ node, depth }) => (
            <option key={node.id} value={node.id}>
              {'— '.repeat(depth)}
              {node.name}
            </option>
          ))}
        </Select>
      </div>
      <FormError message={error} />
      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" onClick={onDone} disabled={form.formState.isSubmitting}>
          Cancel
        </Button>
        <Button type="submit" disabled={form.formState.isSubmitting}>
          Move
        </Button>
      </div>
    </form>
  )
}

function AttributeDefinitionCreateForm({ categoryId }: { categoryId: string }) {
  const toast = useToast()
  const { organizationId } = useShell()
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const form = useForm<z.infer<typeof attributeDefCreateSchema>>({
    resolver: zodResolver(attributeDefCreateSchema),
    defaultValues: { key: '', label: '', data_type: 'text', required: false, options: '' },
  })
  const dataType = form.watch('data_type')

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null)
    try {
      await createAttributeDefinition({
        category_id: categoryId,
        key: values.key,
        label: values.label,
        data_type: values.data_type,
        required: values.required,
        options: values.data_type === 'single_select' ? parseOptions(values.options) : null,
      })
      await queryClient.invalidateQueries({
        queryKey: ['org', organizationId, 'attribute-definitions', categoryId],
      })
      toast.success('Attribute definition created.')
      form.reset()
    } catch (err) {
      setError(describeApiError(err))
    }
  })

  return (
    <form onSubmit={onSubmit} className="grid gap-3 sm:grid-cols-2" noValidate>
      <div className="flex flex-col gap-2">
        <Label htmlFor="attr-key">Key *</Label>
        <Input
          id="attr-key"
          placeholder="e.g. ram_gb"
          aria-invalid={form.formState.errors.key ? true : undefined}
          {...form.register('key')}
        />
        {form.formState.errors.key && (
          <p className="text-destructive text-sm">{form.formState.errors.key.message}</p>
        )}
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor="attr-label">Label *</Label>
        <Input
          id="attr-label"
          aria-invalid={form.formState.errors.label ? true : undefined}
          {...form.register('label')}
        />
        {form.formState.errors.label && (
          <p className="text-destructive text-sm">{form.formState.errors.label.message}</p>
        )}
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor="attr-type">Type *</Label>
        <Select id="attr-type" {...form.register('data_type')}>
          <option value="text">Text</option>
          <option value="number">Number</option>
          <option value="boolean">Boolean</option>
          <option value="single_select">Single select</option>
        </Select>
      </div>
      <div className="flex items-center gap-2 pt-6">
        <input
          id="attr-required"
          type="checkbox"
          className="border-input size-4 rounded"
          {...form.register('required')}
        />
        <Label htmlFor="attr-required">Required</Label>
      </div>
      {dataType === 'single_select' && (
        <div className="flex flex-col gap-2 sm:col-span-2">
          <Label htmlFor="attr-options">Options (comma-separated) *</Label>
          <Input
            id="attr-options"
            placeholder="e.g. wool, cotton, cashmere"
            aria-invalid={form.formState.errors.options ? true : undefined}
            {...form.register('options')}
          />
          {form.formState.errors.options && (
            <p className="text-destructive text-sm">{form.formState.errors.options.message}</p>
          )}
        </div>
      )}
      <div className="flex items-end">
        <Button type="submit" disabled={form.formState.isSubmitting}>
          <Plus className="size-4" aria-hidden="true" />
          Add attribute
        </Button>
      </div>
      <div className="sm:col-span-2">
        <FormError message={error} />
      </div>
    </form>
  )
}

function AttributeDefinitionEditDialog({
  definition,
  onDone,
}: {
  definition: AttributeDefinition
  onDone: () => void
}) {
  const toast = useToast()
  const { organizationId } = useShell()
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const form = useForm<z.infer<typeof attributeDefEditSchema>>({
    resolver: zodResolver(attributeDefEditSchema),
    defaultValues: {
      label: definition.label,
      required: definition.required,
      options: definition.options?.join(', ') ?? '',
    },
  })

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null)
    try {
      await updateAttributeDefinition(definition.id, {
        label: values.label,
        required: values.required,
        options:
          definition.data_type === 'single_select'
            ? parseOptions(values.options) ?? []
            : null,
      })
      await queryClient.invalidateQueries({
        queryKey: ['org', organizationId, 'attribute-definitions', definition.category_id],
      })
      toast.success('Attribute definition updated.')
      onDone()
    } catch (err) {
      setError(describeApiError(err))
    }
  })

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4" noValidate>
      <div className="flex flex-col gap-2">
        <Label htmlFor="edit-attr-label">Label *</Label>
        <Input
          id="edit-attr-label"
          aria-invalid={form.formState.errors.label ? true : undefined}
          {...form.register('label')}
        />
        {form.formState.errors.label && (
          <p className="text-destructive text-sm">{form.formState.errors.label.message}</p>
        )}
      </div>
      <div className="flex items-center gap-2">
        <input
          id="edit-attr-required"
          type="checkbox"
          className="border-input size-4 rounded"
          {...form.register('required')}
        />
        <Label htmlFor="edit-attr-required">Required</Label>
      </div>
      {definition.data_type === 'single_select' && (
        <div className="flex flex-col gap-2">
          <Label htmlFor="edit-attr-options">Options (comma-separated)</Label>
          <Input id="edit-attr-options" {...form.register('options')} />
        </div>
      )}
      <FormError message={error} />
      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" onClick={onDone} disabled={form.formState.isSubmitting}>
          Cancel
        </Button>
        <Button type="submit" disabled={form.formState.isSubmitting}>
          Save
        </Button>
      </div>
    </form>
  )
}

function UnitCreateForm() {
  const toast = useToast()
  const { organizationId } = useShell()
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const form = useForm<z.infer<typeof unitCreateSchema>>({
    resolver: zodResolver(unitCreateSchema),
    defaultValues: { code: '', name: '', precision: '0' },
  })

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null)
    try {
      await createUnit({ code: values.code, name: values.name, precision: Number(values.precision) })
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'units'] })
      toast.success('Unit created.')
      form.reset()
    } catch (err) {
      setError(describeApiError(err))
    }
  })

  return (
    <form onSubmit={onSubmit} className="grid gap-3 sm:grid-cols-[1fr_1fr_auto_auto]" noValidate>
      <div className="flex flex-col gap-2">
        <Label htmlFor="unit-code">Code *</Label>
        <Input
          id="unit-code"
          placeholder="e.g. pcs"
          aria-invalid={form.formState.errors.code ? true : undefined}
          {...form.register('code')}
        />
        {form.formState.errors.code && (
          <p className="text-destructive text-sm">{form.formState.errors.code.message}</p>
        )}
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor="unit-name">Name *</Label>
        <Input
          id="unit-name"
          aria-invalid={form.formState.errors.name ? true : undefined}
          {...form.register('name')}
        />
        {form.formState.errors.name && (
          <p className="text-destructive text-sm">{form.formState.errors.name.message}</p>
        )}
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor="unit-precision">Precision</Label>
        <Select id="unit-precision" {...form.register('precision')}>
          {[0, 1, 2, 3, 4, 5, 6].map((value) => (
            <option key={value} value={String(value)}>
              {value}
            </option>
          ))}
        </Select>
      </div>
      <div className="flex items-end">
        <Button type="submit" disabled={form.formState.isSubmitting}>
          <Plus className="size-4" aria-hidden="true" />
          Add unit
        </Button>
      </div>
      <div className="sm:col-span-4">
        <FormError message={error} />
      </div>
    </form>
  )
}

function UnitEditDialog({ unit, onDone }: { unit: Unit; onDone: () => void }) {
  const toast = useToast()
  const { organizationId } = useShell()
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const form = useForm<z.infer<typeof unitEditSchema>>({
    resolver: zodResolver(unitEditSchema),
    defaultValues: { name: unit.name, precision: String(unit.precision) },
  })

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null)
    try {
      await updateUnit(unit.id, { name: values.name, precision: Number(values.precision) })
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'units'] })
      toast.success('Unit updated.')
      onDone()
    } catch (err) {
      setError(describeApiError(err))
    }
  })

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4" noValidate>
      <div className="flex flex-col gap-2">
        <Label htmlFor="edit-unit-name">Name *</Label>
        <Input
          id="edit-unit-name"
          aria-invalid={form.formState.errors.name ? true : undefined}
          {...form.register('name')}
        />
        {form.formState.errors.name && (
          <p className="text-destructive text-sm">{form.formState.errors.name.message}</p>
        )}
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor="edit-unit-precision">Precision</Label>
        <Select id="edit-unit-precision" {...form.register('precision')}>
          {[0, 1, 2, 3, 4, 5, 6].map((value) => (
            <option key={value} value={String(value)}>
              {value}
            </option>
          ))}
        </Select>
      </div>
      <FormError message={error} />
      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" onClick={onDone} disabled={form.formState.isSubmitting}>
          Cancel
        </Button>
        <Button type="submit" disabled={form.formState.isSubmitting}>
          Save
        </Button>
      </div>
    </form>
  )
}

// --- tree row ---

interface RowActions {
  onSelect: (node: CategoryTreeNode) => void
  onRename: (node: CategoryTreeNode) => void
  onMove: (node: CategoryTreeNode) => void
  onArchive: (node: CategoryTreeNode) => void
}

function CategoryNodeRow({
  node,
  depth,
  canWrite,
  selectedId,
  actions,
}: {
  node: CategoryTreeNode
  depth: number
  canWrite: boolean
  selectedId: string | null
  actions: RowActions
}) {
  const isSelected = selectedId === node.id
  return (
    <>
      <div
        className={`flex items-center gap-2 rounded-md px-2 py-1.5 text-sm ${
          isSelected ? 'bg-accent font-medium' : ''
        }`}
        style={{ marginLeft: depth * 20 }}
      >
        <span>{node.name}</span>
        <StatusBadge status={node.status} />
        <div className="ml-auto flex gap-1">
          <Button variant="ghost" size="sm" onClick={() => actions.onSelect(node)}>
            Attributes
          </Button>
          {canWrite && node.status === 'active' && (
            <>
              <Button
                variant="ghost"
                size="sm"
                aria-label={`Rename ${node.name}`}
                onClick={() => actions.onRename(node)}
              >
                <Pencil className="size-4" aria-hidden="true" />
              </Button>
              <Button variant="ghost" size="sm" onClick={() => actions.onMove(node)}>
                Move
              </Button>
              <Button
                variant="ghost"
                size="sm"
                aria-label={`Archive ${node.name}`}
                onClick={() => actions.onArchive(node)}
              >
                <Archive className="size-4" aria-hidden="true" />
              </Button>
            </>
          )}
        </div>
      </div>
      {node.children.map((child) => (
        <CategoryNodeRow
          key={child.id}
          node={child}
          depth={depth + 1}
          canWrite={canWrite}
          selectedId={selectedId}
          actions={actions}
        />
      ))}
    </>
  )
}

// --- main page ---

const definitionColumnHelper = createColumnHelper<typeof TABLE_FEATURES, AttributeDefinition>()
const unitColumnHelper = createColumnHelper<typeof TABLE_FEATURES, Unit>()

export function CategoriesPage() {
  const { organizationId, role } = useShell()
  const canWrite = canWriteCatalog(role)
  const queryClient = useQueryClient()
  const toast = useToast()

  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [renaming, setRenaming] = useState<CategoryTreeNode | null>(null)
  const [moving, setMoving] = useState<CategoryTreeNode | null>(null)
  const [archiving, setArchiving] = useState<CategoryTreeNode | null>(null)
  const [editingDefinition, setEditingDefinition] = useState<AttributeDefinition | null>(null)
  const [archivingDefinition, setArchivingDefinition] = useState<AttributeDefinition | null>(null)
  const [editingUnit, setEditingUnit] = useState<Unit | null>(null)

  const treeQuery = useQuery({
    queryKey: ['org', organizationId, 'categories-tree'],
    queryFn: () => categoryTree(),
  })
  const tree = treeQuery.data ?? []
  const flatActive = flattenTree(tree).filter(({ node }) => node.status === 'active')
  const selected = selectedId ? findNode(tree, selectedId) : null

  const definitionsQuery = useQuery({
    enabled: Boolean(selectedId),
    queryKey: ['org', organizationId, 'attribute-definitions', selectedId],
    queryFn: () => listAttributeDefinitions({ category_id: selectedId!, limit: 100 }),
  })
  const unitsQuery = useQuery({
    queryKey: ['org', organizationId, 'units'],
    queryFn: () => listUnits({ limit: 100 }),
  })

  const onArchiveCategory = async (): Promise<void> => {
    if (!archiving) {
      return
    }
    try {
      await archiveCategory(archiving.id)
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'categories-tree'] })
      toast.success('Category archived.')
      setArchiving(null)
      if (selectedId === archiving.id) {
        setSelectedId(null)
      }
    } catch (err) {
      toast.error(describeApiError(err))
    }
  }

  const onArchiveDefinition = async (): Promise<void> => {
    if (!archivingDefinition) {
      return
    }
    try {
      await archiveAttributeDefinition(archivingDefinition.id)
      await queryClient.invalidateQueries({
        queryKey: ['org', organizationId, 'attribute-definitions', archivingDefinition.category_id],
      })
      toast.success('Attribute definition archived.')
      setArchivingDefinition(null)
    } catch (err) {
      toast.error(describeApiError(err))
    }
  }

  const definitionColumns = definitionColumnHelper.columns([
    definitionColumnHelper.accessor('key', { header: 'Key' }),
    definitionColumnHelper.accessor('label', { header: 'Label' }),
    definitionColumnHelper.accessor('data_type', { header: 'Type' }),
    definitionColumnHelper.accessor('required', {
      header: 'Required',
      cell: (info) => (info.getValue() ? 'Yes' : 'No'),
    }),
    definitionColumnHelper.accessor('options', {
      header: 'Options',
      cell: (info) => (info.getValue() ?? []).join(', ') || '—',
    }),
    definitionColumnHelper.accessor('status', {
      header: 'Status',
      cell: (info) => <StatusBadge status={info.getValue()} />,
    }),
    ...(canWrite
      ? [
          definitionColumnHelper.display({
            id: 'actions',
            header: 'Actions',
            cell: (info) => {
              const definition = info.row.original
              return (
                <div className="flex gap-1">
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label={`Edit attribute ${definition.key}`}
                    onClick={() => setEditingDefinition(definition)}
                  >
                    <Pencil className="size-4" aria-hidden="true" />
                  </Button>
                  {definition.status === 'active' && (
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={`Archive attribute ${definition.key}`}
                      onClick={() => setArchivingDefinition(definition)}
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

  const unitColumns = unitColumnHelper.columns([
    unitColumnHelper.accessor('code', { header: 'Code' }),
    unitColumnHelper.accessor('name', { header: 'Name' }),
    unitColumnHelper.accessor('precision', { header: 'Precision' }),
    ...(canWrite
      ? [
          unitColumnHelper.display({
            id: 'actions',
            header: 'Actions',
            cell: (info) => (
              <Button
                variant="ghost"
                size="icon"
                aria-label={`Edit unit ${info.row.original.code}`}
                onClick={() => setEditingUnit(info.row.original)}
              >
                <Pencil className="size-4" aria-hidden="true" />
              </Button>
            ),
          }),
        ]
      : []),
  ])

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-2xl font-semibold tracking-tight">Categories</h1>
      {!canWrite && <NoPermission action="create or edit categories" />}

      <Card>
        <CardHeader>
          <CardTitle>Category tree</CardTitle>
          <CardDescription>
            Categories organize your products. Attribute definitions belong to a category and drive the
            dynamic fields on product forms.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {treeQuery.isPending && <Skeleton className="h-24 w-full" />}
          {treeQuery.isError && (
            <p className="text-destructive text-sm">Failed to load categories. Please try again.</p>
          )}
          {treeQuery.data &&
            (tree.length === 0 ? (
              <EmptyState
                title="No categories yet"
                guidance="Create your first category (e.g. Electronics), then optionally nest children under it."
              />
            ) : (
              <div className="flex flex-col">
                {tree.map((node) => (
                  <CategoryNodeRow
                    key={node.id}
                    node={node}
                    depth={0}
                    canWrite={canWrite}
                    selectedId={selectedId}
                    actions={{
                      onSelect: (target) => setSelectedId(target.id),
                      onRename: setRenaming,
                      onMove: setMoving,
                      onArchive: setArchiving,
                    }}
                  />
                ))}
              </div>
            ))}
          {canWrite && <CategoryCreateForm flatActive={flatActive} />}
        </CardContent>
      </Card>

      {selected && (
        <Card>
          <CardHeader>
            <CardTitle>Attribute definitions — {selected.name}</CardTitle>
            <CardDescription>
              Defined attributes appear as typed fields on products in this category.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            {definitionsQuery.isPending && <Skeleton className="h-16 w-full" />}
            {definitionsQuery.data && (
              <DataTable
                columns={definitionColumns}
                data={definitionsQuery.data.items}
                empty={
                  <EmptyState
                    title="No attribute definitions"
                    guidance="Add attributes like brand (text) or ram_gb (number) to capture structured product details."
                  />
                }
              />
            )}
            {canWrite && <AttributeDefinitionCreateForm categoryId={selected.id} />}
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <CardTitle>Units of measure</CardTitle>
          <CardDescription>Units are required for product variants (e.g. pcs, kg, box).</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {unitsQuery.isPending && <Skeleton className="h-16 w-full" />}
          {unitsQuery.data && (
            <DataTable
              columns={unitColumns}
              data={unitsQuery.data.items}
              empty={
                <EmptyState
                  title="No units yet"
                  guidance="Create at least one unit (e.g. pcs — Pieces) before adding product variants."
                />
              }
            />
          )}
          {canWrite && <UnitCreateForm />}
        </CardContent>
      </Card>

      <FormDialog
        open={renaming !== null}
        title={renaming ? `Rename ${renaming.name}` : 'Rename category'}
        onOpenChange={(open) => {
          if (!open) {
            setRenaming(null)
          }
        }}
      >
        {renaming && <RenameCategoryDialog key={renaming.id} category={renaming} onDone={() => setRenaming(null)} />}
      </FormDialog>

      <FormDialog
        open={moving !== null}
        title={moving ? `Move ${moving.name}` : 'Move category'}
        description="A category cannot become a child of its own subtree — descendants are excluded."
        onOpenChange={(open) => {
          if (!open) {
            setMoving(null)
          }
        }}
      >
        {moving && (
          <MoveCategoryDialog key={moving.id} category={moving} tree={tree} onDone={() => setMoving(null)} />
        )}
      </FormDialog>

      <ConfirmDialog
        open={archiving !== null}
        title={archiving ? `Archive ${archiving.name}?` : 'Archive category?'}
        description="The category is soft-archived — products keep their history, but the category accepts nothing new."
        confirmLabel="Archive category"
        destructive
        onConfirm={() => void onArchiveCategory()}
        onOpenChange={(open) => {
          if (!open) {
            setArchiving(null)
          }
        }}
      />

      <FormDialog
        open={editingDefinition !== null}
        title={editingDefinition ? `Edit attribute ${editingDefinition.key}` : 'Edit attribute'}
        onOpenChange={(open) => {
          if (!open) {
            setEditingDefinition(null)
          }
        }}
      >
        {editingDefinition && (
          <AttributeDefinitionEditDialog
            key={editingDefinition.id}
            definition={editingDefinition}
            onDone={() => setEditingDefinition(null)}
          />
        )}
      </FormDialog>

      <ConfirmDialog
        open={archivingDefinition !== null}
        title={
          archivingDefinition ? `Archive attribute ${archivingDefinition.key}?` : 'Archive attribute?'
        }
        description="Products keep their stored values; the attribute just stops being offered on forms."
        confirmLabel="Archive attribute"
        destructive
        onConfirm={() => void onArchiveDefinition()}
        onOpenChange={(open) => {
          if (!open) {
            setArchivingDefinition(null)
          }
        }}
      />

      <FormDialog
        open={editingUnit !== null}
        title={editingUnit ? `Edit unit ${editingUnit.code}` : 'Edit unit'}
        onOpenChange={(open) => {
          if (!open) {
            setEditingUnit(null)
          }
        }}
      >
        {editingUnit && <UnitEditDialog key={editingUnit.id} unit={editingUnit} onDone={() => setEditingUnit(null)} />}
      </FormDialog>
    </div>
  )
}
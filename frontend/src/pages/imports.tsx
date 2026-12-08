import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createColumnHelper } from '@tanstack/react-table'
import { Upload } from 'lucide-react'
import { useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'

import { DataTable, TABLE_FEATURES } from '@/components/data-table'
import { EmptyState } from '@/components/empty-state'
import { FormError } from '@/components/form-error'
import { NoPermission } from '@/components/no-permission'
import { PaginationFooter } from '@/components/pagination-footer'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { ConfirmDialog } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { useToast } from '@/components/ui/toast'
import { useShell } from '@/layouts/app-shell'
import { commitProductImport, getImportJob, listImportJobs, previewProductImport } from '@/lib/imports-api'
import { describeApiError } from '@/lib/error-messages'
import { formatDateTime } from '@/lib/inventory-utils'
import { canRunImports } from '@/lib/permissions'
import type { ImportJob, ImportRowResult } from '@/types/api'

const MAX_IMPORT_BYTES = 5 * 1024 * 1024
const HISTORY_LIMIT = 10

const rowColumnHelper = createColumnHelper<typeof TABLE_FEATURES, ImportRowResult>()

const rowColumns = rowColumnHelper.columns([
  rowColumnHelper.accessor('row_number', { header: 'Row' }),
  rowColumnHelper.accessor('status', {
    header: 'Status',
    cell: (info) => <StatusBadge status={info.getValue()} />,
  }),
  rowColumnHelper.accessor('action', {
    header: 'Action',
    cell: (info) => info.getValue() ?? '—',
  }),
  rowColumnHelper.display({
    id: 'reasons',
    header: 'Reasons',
    cell: ({ row }) => {
      const errors = row.original.errors
      if (errors.length === 0) {
        return <span className="text-muted-foreground">—</span>
      }
      return (
        <ul className="flex flex-col gap-0.5">
          {errors.map((error, index) => (
            <li key={index}>{error.message}</li>
          ))}
        </ul>
      )
    },
  }),
])

const jobColumnHelper = createColumnHelper<typeof TABLE_FEATURES, ImportJob>()

const jobColumns = jobColumnHelper.columns([
  jobColumnHelper.accessor('filename', { header: 'File' }),
  jobColumnHelper.accessor('status', {
    header: 'Status',
    cell: (info) => <StatusBadge status={info.getValue()} />,
  }),
  jobColumnHelper.accessor('total_rows', { header: 'Rows' }),
  jobColumnHelper.accessor('created_at', {
    header: 'Uploaded',
    cell: (info) => formatDateTime(info.getValue()),
  }),
  jobColumnHelper.display({
    id: 'open',
    header: '',
    cell: ({ row }) => (
      <Button asChild size="sm" variant="outline">
        <Link to={`/app/imports?job=${row.original.id}`}>Open</Link>
      </Button>
    ),
  }),
])

/** Upload step: client-side pre-checks only — the server remains the enforcer. */
function UploadCard({ onUploaded }: { onUploaded: (jobId: string) => void }) {
  const { organizationId } = useShell()
  const queryClient = useQueryClient()
  const [selectedFile, setSelectedFile] = useState<File | null>(null)
  const [fileError, setFileError] = useState<string | null>(null)
  const [uploadError, setUploadError] = useState<string | null>(null)

  const previewMutation = useMutation({
    mutationFn: (file: File) => previewProductImport(file),
    onSuccess: async (data) => {
      // The new job must appear in the history immediately.
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'import-jobs'] })
      onUploaded(data.job_id)
    },
    onError: (error) => setUploadError(describeApiError(error)),
  })

  const onFileSelected = (file: File | null): void => {
    setFileError(null)
    setUploadError(null)
    setSelectedFile(null)
    if (!file) {
      return
    }
    if (!file.name.toLowerCase().endsWith('.csv')) {
      setFileError('Only .csv files are supported.')
      return
    }
    if (file.size > MAX_IMPORT_BYTES) {
      setFileError('File exceeds the 5 MB limit.')
      return
    }
    setSelectedFile(file)
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Upload a CSV</CardTitle>
        <CardDescription>
          Required columns: sku, product_name, category_path, unit_code, cost_price, sale_price.
          Optional: barcode, description, attr:&lt;key&gt;. At most 5 MB and 5,000 rows. Existing
          SKUs are updated; duplicates within the file are rejected.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="flex flex-col gap-2">
          <Label htmlFor="import-file">CSV file</Label>
          <Input
            id="import-file"
            name="file"
            type="file"
            accept=".csv,text/csv"
            aria-invalid={fileError ? true : undefined}
            onChange={(event) => onFileSelected(event.target.files?.[0] ?? null)}
          />
          {fileError && <p className="text-destructive text-sm">{fileError}</p>}
        </div>
        <div className="flex items-center gap-3">
          <Button
            type="button"
            disabled={!selectedFile || previewMutation.isPending}
            onClick={() => selectedFile && previewMutation.mutate(selectedFile)}
          >
            <Upload className="size-4" aria-hidden="true" />
            Preview import
          </Button>
          {previewMutation.isPending && (
            <span className="text-muted-foreground text-sm">Validating every row…</span>
          )}
        </div>
        <FormError message={uploadError} />
      </CardContent>
    </Card>
  )
}

/**
 * Preview/commit step for one job. The job id lives in the URL (?job=) so a
 * pending import is addressable — a stale tab that commits after another
 * tab surfaces the server's 409 import_stale instead of a false success.
 */
function JobView({ jobId, onStartNew }: { jobId: string; onStartNew: () => void }) {
  const { organizationId } = useShell()
  const toast = useToast()
  const queryClient = useQueryClient()
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [commitError, setCommitError] = useState<string | null>(null)

  const jobQuery = useQuery({
    queryKey: ['org', organizationId, 'import-jobs', 'detail', jobId],
    queryFn: () => getImportJob(jobId),
  })

  const commitMutation = useMutation({
    mutationFn: () => commitProductImport(jobId),
    onSuccess: async () => {
      setConfirmOpen(false)
      setCommitError(null)
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'import-jobs'] })
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'products'] })
      toast.success('Import committed.')
    },
    onError: async (error) => {
      setConfirmOpen(false)
      setCommitError(describeApiError(error))
      // Converge to the server's truth (e.g. another tab committed first).
      await queryClient.invalidateQueries({ queryKey: ['org', organizationId, 'import-jobs'] })
    },
  })

  if (jobQuery.isPending) {
    return (
      <Card>
        <CardContent className="flex flex-col gap-3">
          <Skeleton className="h-5 w-40" />
          <Skeleton className="h-4 w-64" />
          <Skeleton className="h-48 w-full" />
        </CardContent>
      </Card>
    )
  }

  if (jobQuery.isError) {
    return <FormError message={describeApiError(jobQuery.error)} />
  }

  const job = jobQuery.data
  const validCount = job.counts['valid'] ?? 0
  const invalidCount = job.counts['invalid'] ?? 0
  const created = job.counts['created'] ?? 0
  const updated = job.counts['updated'] ?? 0
  const skipped = job.counts['skipped'] ?? 0
  const failed = job.counts['failed'] ?? 0

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="flex items-center gap-2">
            <span>{job.filename}</span>
            <StatusBadge status={job.status} />
          </CardTitle>
          <Button type="button" variant="outline" size="sm" onClick={onStartNew}>
            Start a new import
          </Button>
        </div>
        <CardDescription>
          {job.total_rows} rows · uploaded {formatDateTime(job.created_at)}
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {job.status === 'validated' && (
          <div className="flex flex-col gap-3">
            <p className="text-sm">
              <strong>{validCount} valid</strong> · {invalidCount} invalid. Committing applies the
              valid rows in one transaction; invalid rows are skipped with their reasons.
            </p>
            <div>
              <Button
                type="button"
                disabled={validCount === 0 || commitMutation.isPending}
                onClick={() => setConfirmOpen(true)}
              >
                Commit import
              </Button>
            </div>

          </div>
        )}

        {job.status === 'committed' && (
          <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm">
            <p className="font-medium">Import applied</p>
            <p>
              {created} created · {updated} updated · {skipped} skipped · {failed} failed
            </p>
            <p className="text-muted-foreground mt-1">
              Applied {job.committed_at ? formatDateTime(job.committed_at) : '—'}.{' '}
              <Link to="/app/products" className="underline underline-offset-2">
                View products
              </Link>
            </p>
          </div>
        )}

        {job.status === 'rejected' && (
          <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm">
            <p className="font-medium">File rejected</p>
            <p className="text-muted-foreground">
              The file was rejected during upload — the reason was shown at upload time. Nothing
              was applied.
            </p>
          </div>
        )}

        {job.status === 'failed' && (
          <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm">
            <p className="font-medium">Commit failed</p>
            <p className="text-muted-foreground">
              The commit failed unexpectedly and nothing was applied. Fix the cause and upload
              again.
            </p>
          </div>
        )}

        {/* Outside the status blocks: the reason survives a refetch that
            reveals the job's true state (e.g. a 409 from a stale tab). */}
        <FormError message={commitError} />

        <div>
          <h2 className="mb-2 text-sm font-medium">Row results</h2>
          <DataTable
            columns={rowColumns}
            data={job.validation_results}
            empty={<EmptyState title="No row results" guidance="This job has no row-level results." />}
          />
        </div>

        <ConfirmDialog
          open={confirmOpen}
          title="Apply this import?"
          description={`Committing applies the ${validCount} valid rows in one transaction. The ${invalidCount} invalid rows are skipped.`}
          confirmLabel="Apply import"
          busy={commitMutation.isPending}
          onConfirm={() => commitMutation.mutate()}
          onOpenChange={(open) => {
            if (!open) {
              setConfirmOpen(false)
            }
          }}
        />
      </CardContent>
    </Card>
  )
}

/** Job history: every upload for this organization, newest first. */
function JobHistory() {
  const { organizationId } = useShell()
  const [page, setPage] = useState(0)

  const historyQuery = useQuery({
    queryKey: ['org', organizationId, 'import-jobs', 'list', page],
    queryFn: () => listImportJobs({ limit: HISTORY_LIMIT, offset: page * HISTORY_LIMIT }),
  })

  if (historyQuery.isPending) {
    return (
      <Card>
        <CardContent>
          <Skeleton className="h-32 w-full" />
        </CardContent>
      </Card>
    )
  }

  if (historyQuery.isError) {
    return <FormError message={describeApiError(historyQuery.error)} />
  }

  const history = historyQuery.data

  return (
    <Card>
      <CardHeader>
        <CardTitle>Import history</CardTitle>
        <CardDescription>Every upload for this organization, newest first.</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-2">
        <DataTable
          columns={jobColumns}
          data={history.items}
          empty={
            <EmptyState
              title="No imports yet"
              guidance="Upload a CSV above — every upload appears here with its status."
            />
          }
        />
        <PaginationFooter
          page={page}
          limit={HISTORY_LIMIT}
          total={history.total}
          onPage={setPage}
        />
      </CardContent>
    </Card>
  )
}

/**
 * CSV import wizard (tasks.md §6.4, spec §5.11): upload → per-row preview
 * with row numbers and reasons → commit confirmation → result counts, plus
 * the job history. Visible only to owner/inventory_manager — the server
 * enforces imports.run regardless.
 */
export function ImportsPage() {
  const { role } = useShell()
  const [searchParams, setSearchParams] = useSearchParams()
  const jobId = searchParams.get('job')

  if (!canRunImports(role)) {
    return (
      <div className="flex flex-col gap-4">
        <h1 className="text-2xl font-semibold tracking-tight">Import products</h1>
        <NoPermission action="run CSV imports" />
      </div>
    )
  }

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Import products</h1>
        <p className="text-muted-foreground text-sm">
          Upload a CSV, review every row, then apply the valid rows in one transaction.
        </p>
      </div>
      {jobId ? (
        <JobView jobId={jobId} onStartNew={() => setSearchParams({})} />
      ) : (
        <UploadCard onUploaded={(id) => setSearchParams({ job: id })} />
      )}
      <JobHistory />
    </div>
  )
}
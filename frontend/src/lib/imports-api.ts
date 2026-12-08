/**
 * Typed CSV import API layer (Phase 6). The multipart upload goes through
 * `apiUpload`; the server remains the enforcer for type/size limits.
 */

import { apiFetch, apiUpload } from '@/lib/api-client'
import { withQuery } from '@/lib/catalog-api'
import type { ImportCommitResponse, ImportJob, ImportJobDetail, ImportPreviewResponse, Page } from '@/types/api'

export function previewProductImport(file: File): Promise<ImportPreviewResponse> {
  return apiUpload<ImportPreviewResponse>('/imports/products/preview', file)
}

export function commitProductImport(jobId: string): Promise<ImportCommitResponse> {
  return apiFetch<ImportCommitResponse>('/imports/products/commit', {
    method: 'POST',
    body: { job_id: jobId },
  })
}

export interface ImportJobsParams {
  limit?: number
  offset?: number
}

export function listImportJobs(params: ImportJobsParams = {}): Promise<Page<ImportJob>> {
  return apiFetch<Page<ImportJob>>(withQuery('/imports', params))
}

export function getImportJob(jobId: string): Promise<ImportJobDetail> {
  return apiFetch<ImportJobDetail>(`/imports/${jobId}`)
}
"""imports module router.

Mounted under /api/v1/imports per the design route table (§2.2.2.10):
/imports/products/preview, /imports/products/commit, /imports (job list),
/imports/{id} (job detail). All four require imports.run (owner and
inventory_manager only — permission matrix §2.1.2).
"""
from uuid import UUID

from fastapi import APIRouter, Depends, File, UploadFile, status
from sqlmodel import Session

from inventory_os.config import get_settings
from inventory_os.core.pagination import Page, resolve_pagination
from inventory_os.core.tenant_context import TenantContext, require_permission
from inventory_os.dependencies import get_db_session
from inventory_os.modules.imports import service
from inventory_os.modules.imports.schemas import (
    ImportCommitRequest,
    ImportCommitResponse,
    ImportJobDetailResponse,
    ImportJobResponse,
    ImportPreviewResponse,
)

router = APIRouter()


def _ctx(permission: str):
    return Depends(require_permission(permission))


async def _read_capped(file: UploadFile, cap: int) -> bytes:
    """Read the upload in 1 MiB chunks, stopping once the cap is exceeded.

    The service rejects oversized files on this evidence (413 with the
    limit stated) without buffering an unbounded upload.
    """
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        chunks.append(chunk)
        if total > cap:
            break
    return b"".join(chunks)


@router.post("/products/preview", response_model=ImportPreviewResponse, status_code=status.HTTP_201_CREATED)
async def post_preview(
    file: UploadFile = File(...),
    ctx: TenantContext = _ctx("imports.run"),
    session: Session = Depends(get_db_session),
) -> dict:
    content = await _read_capped(file, get_settings().max_import_bytes)
    return service.preview_import(session, ctx, filename=file.filename or "", content=content)


@router.post("/products/commit", response_model=ImportCommitResponse)
def post_commit(
    payload: ImportCommitRequest,
    ctx: TenantContext = _ctx("imports.run"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.commit_import(session, ctx, job_id=str(payload.job_id))


@router.get("", response_model=Page[ImportJobResponse])
def list_jobs(
    limit: int | None = None,
    offset: int | None = None,
    ctx: TenantContext = _ctx("imports.run"),
    session: Session = Depends(get_db_session),
) -> dict:
    resolved_limit, resolved_offset = resolve_pagination(limit, offset)
    return service.list_jobs(session, ctx, limit=resolved_limit, offset=resolved_offset)


@router.get("/{job_id}", response_model=ImportJobDetailResponse)
def get_job(
    job_id: UUID,
    ctx: TenantContext = _ctx("imports.run"),
    session: Session = Depends(get_db_session),
) -> dict:
    return service.get_job(session, ctx, str(job_id))

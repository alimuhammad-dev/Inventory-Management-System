"""imports module schema layer.

Request models forbid unknown fields; response models mirror the
ImportPreviewView / ImportResultView / ImportJobView contracts (design
§2.2.2.10). Row numbers are spreadsheet-style: the header occupies row 1
and the first data row is row 2.
"""
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ImportCommitRequest(StrictModel):
    job_id: UUID


class ImportRowError(BaseModel):
    code: str
    message: str
    field: str | None = None


class ImportRowResult(BaseModel):
    row_number: int
    status: str  # "valid" | "invalid"
    action: str | None = None  # "create" | "update" — valid rows only
    errors: list[ImportRowError] = []


class ImportPreviewCounts(BaseModel):
    valid: int
    invalid: int


class ImportPreviewResponse(BaseModel):
    job_id: UUID
    filename: str
    total_rows: int
    rows: list[ImportRowResult]
    counts: ImportPreviewCounts


class ImportCommitCounts(BaseModel):
    created: int
    updated: int
    skipped: int
    failed: int


class ImportJobResponse(BaseModel):
    id: UUID
    filename: str
    status: str
    total_rows: int
    counts: dict[str, int]
    actor_id: UUID
    created_at: datetime
    updated_at: datetime
    committed_at: datetime | None = None


class ImportJobDetailResponse(ImportJobResponse):
    validation_results: list[ImportRowResult]


class ImportCommitResponse(BaseModel):
    counts: ImportCommitCounts
    job: ImportJobDetailResponse

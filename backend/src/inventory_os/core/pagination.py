from typing import Any

from pydantic import BaseModel

from inventory_os.config import get_settings
from inventory_os.core.errors import ValidationError


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int


def resolve_pagination(limit: int | None, offset: int | None) -> tuple[int, int]:
    settings = get_settings()
    default = settings.default_page_size
    maximum = settings.max_page_size
    if limit is None:
        limit = default
    if offset is None:
        offset = 0
    if limit < 1:
        raise ValidationError("limit must be >= 1", details=[{"field": "limit", "message": "must be >= 1"}])
    if limit > maximum:
        raise ValidationError(
            f"limit must be <= {maximum}", details=[{"field": "limit", "message": f"must be <= {maximum}"}]
        )
    if offset < 0:
        raise ValidationError("offset must be >= 0", details=[{"field": "offset", "message": "must be >= 0"}])
    return limit, offset


def paginate(items: list[Any], total: int, limit: int, offset: int) -> dict[str, Any]:
    return {"items": items, "total": total, "limit": limit, "offset": offset}
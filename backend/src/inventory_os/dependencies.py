from collections.abc import Generator

from fastapi import Depends, Request
from sqlalchemy.engine import Engine
from sqlmodel import Session

from inventory_os.config import get_settings
from inventory_os.database import get_engine


def get_db_engine() -> Engine:
    return get_engine()


def get_db_session(
    request: Request,
    engine: Engine = Depends(get_db_engine),
) -> Generator[Session, None, None]:
    """Session-per-request unit of work: commit on success, rollback on error.

    The session is registered on ``request.state`` so DBCommitMiddleware can
    commit it before the response is sent — FastAPI runs this generator's
    teardown only after the response has been delivered, which would race the
    client's next request. The teardown commit below stays as a safety net
    (no-op once the middleware has committed). Transaction-local
    ``set_config`` tenant context lives and dies with this transaction, so
    pooled connections can never leak context.
    """
    with Session(engine) as session:
        request.state.db_session = session
        try:
            yield session
            if session.in_transaction():
                session.commit()
        except Exception:
            session.rollback()
            raise


__all__ = ["get_db_engine", "get_db_session", "get_settings"]
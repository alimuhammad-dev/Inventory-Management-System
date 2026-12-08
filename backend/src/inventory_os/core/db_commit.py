"""Commit-barrier middleware: the request's DB transaction commits before the
response is sent.

FastAPI closes dependency-with-yield exit stacks only after the response has
been delivered to the client, so a commit in ``get_db_session``'s teardown
races the client's next request: a follow-up read can execute before the
commit lands, yielding 401/403 "not visible yet" or stale data. This
middleware closes that window by committing the request-scoped session when
the response starts.
"""

from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class DBCommitMiddleware:
    """Commit the request-scoped DB session before the response leaves.

    ``get_db_session`` registers its session on ``request.state`` (backed by
    ``scope["state"]``). On successful responses (status < 400) the session is
    committed before ``http.response.start`` is forwarded, so any client
    follow-up request is guaranteed to observe the writes. Error responses
    skip the commit; the dependency teardown still rolls those sessions back.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start" and message["status"] < 400:
                session = scope.get("state", {}).get("db_session")
                if session is not None and session.in_transaction():
                    await run_in_threadpool(session.commit)
            await send(message)

        await self.app(scope, receive, send_wrapper)
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.orm import sessionmaker
from starlette.routing import Route

from app.api.accounts import router
from app.config import Settings, settings
from app.db import SessionLocal
from app.mcp_server import BearerEndpoint, session_manager
from app.seed import initialize


def create_app(sessions: sessionmaker = SessionLocal, options: Settings = settings) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        with sessions() as db:
            await asyncio.to_thread(initialize, db.get_bind())
        manager = session_manager(sessions, options)
        app.state.manager = manager
        async with manager.run():
            yield

    app = FastAPI(lifespan=lifespan, redirect_slashes=False)
    app.state.sessions = sessions
    app.state.settings = options
    app.include_router(router)
    endpoint = BearerEndpoint(sessions)
    # Mounting a subapplication would redirect the bare path to its trailing slash.
    for path in ("/mcp", "/mcp/"):
        app.router.routes.append(Route(path, endpoint, name="mcp"))

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request: Request, exc: RequestValidationError):
        # The default validation response echoes input, which can contain a password.
        details = [{"loc": issue["loc"], "type": issue["type"]} for issue in exc.errors()]
        return JSONResponse({"detail": details}, status_code=422)

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    return app


app = create_app()

import asyncio
import logging
import mimetypes
from collections import Counter
from contextlib import asynccontextmanager
from pathlib import Path

from anyio.to_thread import current_default_thread_limiter
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.orm import sessionmaker
from mcp.server.transport_security import RequestBodyLimitMiddleware
from starlette.routing import Route
from starlette.staticfiles import StaticFiles

from app.agent.llm import Model, configured_model
from app.agent.prompts import load_rules
from app.api import accounts, chat, commerce, connect, group, second_step
from app.api.headers import SecretsStayOut, SecurityHeaders, docs_page
from app.auth import Pace
from app.config import Settings, settings
from app.db import SessionLocal
from app.mcp_server import BearerEndpoint, session_manager
from app.seed import initialize


WEB = Path(__file__).with_name("web")
# A chat keeps a thread while the model thinks. The usual 40 made visitor 41 wait to see the page.
THREADS = 200
# Python 3.12 has no name for this type, and a font served as unknown bytes is easy for a proxy to refuse.
mimetypes.add_type("font/woff2", ".woff2")
logging.getLogger("uvicorn.access").addFilter(SecretsStayOut())


def create_app(sessions: sessionmaker = SessionLocal, options: Settings = settings,
               model: Model | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        current_default_thread_limiter().total_tokens = THREADS
        with sessions() as db:
            await asyncio.to_thread(initialize, db.get_bind())
        manager = session_manager(sessions, options)
        app.state.manager = manager
        app.state.model = model if model is not None else configured_model(options)
        app.state.rules = load_rules()
        try:
            async with manager.run():
                yield
        finally:
            if model is None:
                app.state.model.close()

    app = FastAPI(title="Twiggy commerce API", lifespan=lifespan, redirect_slashes=False,
                  docs_url=None, redoc_url=None)
    app.state.sessions = sessions
    app.state.settings = options
    app.state.pace = Pace()
    app.state.following = Counter()  # Open tracking streams of each person.
    # The longest honest request has a few thousand bytes. Reading more than this costs everybody else time.
    app.add_middleware(RequestBodyLimitMiddleware, max_body_size=64_000)
    app.add_middleware(SecurityHeaders)
    for part in (accounts, second_step, commerce, chat, connect, group):
        app.include_router(part.router, dependencies=[Depends(accounts.keep_pace)])
    app.router.routes.extend(connect.app_routes)
    app.add_api_route("/docs", docs_page, include_in_schema=False)
    endpoint = BearerEndpoint(sessions)
    # Mounting a subapplication would redirect the bare path to its trailing slash.
    for path in ("/mcp", "/mcp/"):
        app.router.routes.append(Route(path, endpoint, name="mcp"))

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request: Request, exc: RequestValidationError):
        # The default validation response echoes input, which can contain a password.
        details = [{"loc": issue["loc"], "type": issue["type"]} for issue in exc.errors()[:20]]
        return JSONResponse({"detail": details}, status_code=422)

    @app.get("/healthz")
    async def health():
        return {"status": "ok"}

    if WEB.is_dir():
        app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
    return app


app = create_app()

"""FastAPI entrypoint cho Notifi (Scale Foundation)."""

from contextlib import asynccontextmanager
import html
import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.db import close_pool, init_db
from app.queue import close_redis_pools
from app.routers import devices, dlq, events, notifications, ops

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    logger.info("Database initialized backend=%s", get_settings().db_backend)
    try:
        yield
    finally:
        close_redis_pools()
        close_pool()


app = FastAPI(
    title="Notifi API",
    description="Backend Notifi (Scale Foundation: PostgreSQL/SQLite, Redis Pool + AOF, Priority Queue, Sweeper).",
    version="0.5-scale-foundation",
    lifespan=lifespan,
)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    _request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    errors = exc.errors()
    if any(err.get("type") == "json_invalid" for err in errors):
        return JSONResponse(
            status_code=400,
            content={"detail": "Body không phải JSON hợp lệ"},
        )
    return JSONResponse(
        status_code=422,
        content={"detail": jsonable_encoder(errors)},
    )


@app.exception_handler(Exception)
async def global_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled server exception: %s", type(exc).__name__)
    return JSONResponse(
        status_code=500,
        content={"detail": "Lỗi hệ thống"},
    )


@app.middleware("http")
async def disable_static_cache(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def _render_web_index() -> HTMLResponse:
    settings = get_settings()
    template = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    device_id = html.escape(settings.web_device_id, quote=True)
    rendered = template.replace("{{WEB_DEVICE_ID}}", device_id)
    return HTMLResponse(content=rendered, headers={"Cache-Control": "no-store"})


@app.get("/", include_in_schema=False)
def web_root() -> HTMLResponse:
    return _render_web_index()


@app.get("/static/index.html", include_in_schema=False)
def web_static_index() -> HTMLResponse:
    return _render_web_index()


app.include_router(devices.router)
app.include_router(notifications.router)
app.include_router(events.router)
app.include_router(dlq.router)
app.include_router(ops.router)

if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/health", tags=["health"])
def health() -> dict[str, str]:
    return {"status": "ok"}

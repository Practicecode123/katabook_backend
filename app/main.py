import logging
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.config import get_settings
from app.database import close_mongo_connection, get_mongo_client
from app.routers import auth, clients, dashboard, dues, payments, users
from app.security import limiter
from app.seed import init_db_and_seed

settings = get_settings()
logger = logging.getLogger("khatabook")


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        await init_db_and_seed()
    except Exception as exc:
        logger.error("MongoDB startup initialization failed: %s", exc)
    yield
    await close_mongo_connection()


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="Production MongoDB Atlas REST API for KhataBook Pro",
    lifespan=lifespan,
    redirect_slashes=False,
)

raw_frontend = os.getenv("FRONTEND_URL", settings.frontend_url)
origins: list[str] = []
for raw in raw_frontend.split(","):
    cleaned = raw.strip().rstrip("/")
    if not cleaned:
        continue
    if not cleaned.startswith(("http://", "https://")):
        cleaned = f"https://{cleaned}"
    if cleaned not in origins:
        origins.append(cleaned)

for default_origin in (
    "https://sunildue.vercel.app",
    "http://localhost:5173",
    "http://localhost:5174",
):
    if default_origin not in origins:
        origins.append(default_origin)

print(f"Startup CORS allowed_origins: {origins}")

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
    max_age=600,
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


@app.exception_handler(HTTPException)
async def http_exception_handler(_: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=exc.headers,
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(_: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled server error: %s", exc)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
    )


app.include_router(auth.router)
app.include_router(users.router)
app.include_router(clients.router)
app.include_router(dues.router)
app.include_router(payments.router)
app.include_router(dashboard.router)


@app.get("/", tags=["Health"])
@app.get("/health", tags=["Health"])
@app.get("/api/health", tags=["Health"])
async def health_check() -> dict[str, str]:
    """Verify that the backend service and MongoDB Atlas are reachable."""
    db_status = "connected"
    try:
        await get_mongo_client().admin.command("ping")
    except Exception:
        db_status = "disconnected"
    return {
        "status": "ok",
        "db": db_status,
        "service": settings.app_name,
        "environment": settings.environment,
        "database": f"mongodb:{db_status}",
    }

import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.config import get_settings
from app.database import get_mongo_client
from app.routers import auth, clients, dashboard, dues, payments, users
from app.security import limiter
from app.seed import init_db_and_seed

settings = get_settings()
logger = logging.getLogger("khatabook")


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        init_db_and_seed()
    except Exception as exc:
        logger.error("MongoDB startup initialization failed: %s", exc)
    yield


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="Production MongoDB Atlas REST API for KhataBook Pro",
    lifespan=lifespan,
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_url],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(clients.router)
app.include_router(dues.router)
app.include_router(payments.router)
app.include_router(dashboard.router)


@app.get("/api/health", tags=["Health"])
def health_check() -> dict[str, str]:
    """Verify that the backend service and MongoDB Atlas are reachable."""
    db_status = "connected"
    try:
        get_mongo_client().admin.command("ping")
    except Exception:
        db_status = "disconnected"
    return {
        "status": "ok",
        "service": settings.app_name,
        "environment": settings.environment,
        "database": f"mongodb:{db_status}",
    }

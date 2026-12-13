import sys
from contextlib import asynccontextmanager

from app.core.config import HOST, PORT
from app.core.frontend import mount_frontend
from app.db import close_db, init_db
from app.middlewares import LoggingMiddleware, MetricsMiddleware
from app.routes import api_router
from app.utils import get_lan_ip, logger
from fastapi import FastAPI


# Add a context lifespan to handle startup and shutdown logic
@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()

    lan_ip = get_lan_ip()
    if lan_ip:
        logger.info(
            f"Server running locally on http://localhost:{PORT} on LAN http://{lan_ip}:{PORT}"
        )
    else:
        logger.error(
            "The server is running but we failed to get LAN address for the server"
        )

    yield
    await close_db()


# Create the fastapi app instance
def create_app() -> FastAPI:
    app = FastAPI(
        title="Messaging API",
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url="/api/redoc",
        openapi_url="/api/openapi.json",
    )
    # Add middlewares
    app.add_middleware(LoggingMiddleware)
    app.add_middleware(MetricsMiddleware)

    # Mount routes
    app.include_router(api_router)
    mount_frontend(app)
    return app


app = create_app()
# Run the server for fastapi
if __name__ == "__main__":
    import uvicorn

    reload = "--prod" not in sys.argv
    uvicorn.run(
        "app.main:app",
        host=HOST,
        port=PORT,
        reload=reload,
        ws_ping_interval=5,
        ws_ping_timeout=5,
        access_log=False,
        log_level="error",
    )

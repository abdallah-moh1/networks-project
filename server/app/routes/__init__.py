from app.routes.http_messages import router as http_messages_router
from app.routes.chat_history import router as chat_history_router
from app.routes.chats import router as chats_router
from app.routes.health import router as health_router
from app.routes.metrics import router as metrics_router
from app.routes.users import router as users_router
from app.routes.websocket import router as websocket_router
from app.routes.auth import router as auth_router
from fastapi import APIRouter

api_router = APIRouter(prefix="/api")

api_router.include_router(health_router)
api_router.include_router(metrics_router)
api_router.include_router(users_router)
api_router.include_router(chats_router)
api_router.include_router(chat_history_router)
api_router.include_router(websocket_router)
api_router.include_router(auth_router)
api_router.include_router(http_messages_router)

__all__ = ["api_router"]
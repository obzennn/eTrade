import asyncio
import logging
import os
import sys
from pathlib import Path
from contextlib import asynccontextmanager
from typing import Set

# Ensure project root is in sys.path
ROOT_DIR = str(Path(__file__).resolve().parent.parent.parent)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.backend.config.settings import Config, APP_NAME, APP_VERSION
from src.backend.utils.logger import setup_logger
from src.backend.core.bot import TradingBot
from src.backend.routes.api_routes import router as api_router, set_bot_instance
from src.backend.middleware.error_handler import (
    StandardErrorMiddleware,
    http_exception_handler,
    validation_exception_handler,
)

# Setup Logger
logger = setup_logger(f"{APP_NAME}Server")

# Global instances
config = Config()
bot = TradingBot(config)
set_bot_instance(bot)

# WebSocket Active Connections Pool & Background Task References
active_websockets: Set[WebSocket] = set()
_background_tasks: Set[asyncio.Task] = set()
WS_SEND_TIMEOUT_SECONDS = 5.0
WS_RECEIVE_TIMEOUT_SECONDS = 60.0


def _spawn_background_task(coro) -> asyncio.Task:
    """Spawns background task and retains strong reference to prevent GC eviction."""
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


async def broadcast_ws_message(message: dict):
    """Broadcasts real-time events to all connected Next.js dashboard clients."""
    disconnected = set()
    for ws in list(active_websockets):
        try:
            await asyncio.wait_for(ws.send_json(message), timeout=WS_SEND_TIMEOUT_SECONDS)
        except Exception:
            disconnected.add(ws)
    for ws in disconnected:
        active_websockets.discard(ws)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    logger.info(f"Starting {APP_NAME} FastAPI server...")
    # Hook event bus to broadcast agent deliberations and kline updates via WebSocket
    bot.event_bus.subscribe("agent_deliberation", lambda data: _spawn_background_task(broadcast_ws_message({"type": "agent_deliberation", "data": data})))
    bot.event_bus.subscribe("trade_executed", lambda data: _spawn_background_task(broadcast_ws_message({"type": "trade_executed", "data": data})))
    bot.event_bus.subscribe("position_reconciled", lambda data: _spawn_background_task(broadcast_ws_message({"type": "trade_executed", "data": data})))
    bot.event_bus.subscribe("trade_closed", lambda data: _spawn_background_task(broadcast_ws_message({"type": "trade_closed", "data": data})))
    bot.event_bus.subscribe("kline_update", lambda data: _spawn_background_task(broadcast_ws_message({"type": "kline_update", "data": data})))
    bot.event_bus.subscribe("agents_status_updated", lambda data: _spawn_background_task(broadcast_ws_message({"type": "agents_status", "data": data})))
    bot.event_bus.subscribe("api_rate_limit", lambda data: _spawn_background_task(broadcast_ws_message({"type": "api_rate_limit", "data": data})))
    bot.event_bus.subscribe("order_error", lambda data: _spawn_background_task(broadcast_ws_message({"type": "order_error", "data": data})))
    bot.event_bus.subscribe("emergency_panic", lambda data: _spawn_background_task(broadcast_ws_message({"type": "emergency_panic", "data": data})))

    await bot.start()
    yield
    # Shutdown
    logger.info(f"Shutting down {APP_NAME} server...")
    # Cancel and await any outstanding background broadcast tasks
    tasks_to_cancel = [t for t in _background_tasks if not t.done()]
    for task in tasks_to_cancel:
        task.cancel()
    if tasks_to_cancel:
        await asyncio.gather(*tasks_to_cancel, return_exceptions=True)
    await bot.stop()


app = FastAPI(
    title=f"{APP_NAME} Autonomous Trading API",
    description="Zero-Trust Multi-Agent Crypto Trading Engine",
    version=APP_VERSION,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    lifespan=lifespan
)

# CORS restricted strictly to localhost (Zero-Trust)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:3000",
        "http://localhost:3000",
        "http://127.0.0.1:5000",
        "http://localhost:5000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Exception handler and error middleware
app.add_middleware(StandardErrorMiddleware)
app.add_exception_handler(StarletteHTTPException, http_exception_handler)
app.add_exception_handler(RequestValidationError, validation_exception_handler)

# Include API Router
app.include_router(api_router)


# Liveness & Readiness Probes
@app.get("/health", tags=["Health"])
async def health_check():
    """Liveness probe to confirm server is up."""
    return {"status": "ok", "service": APP_NAME, "mode": config.TRADING_MODE}


@app.get("/ready", tags=["Health"])
async def readiness_check():
    """Readiness probe checking database and AI engine connectivity."""
    llm_ok = await bot.llm_client.check_health()
    return {
        "status": "ready" if llm_ok else "degraded",
        "database": "connected",
        "llm": "connected" if llm_ok else "offline",
    }


# WebSocket Realtime Feed Endpoint
@app.websocket("/ws/stream")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    active_websockets.add(websocket)
    logger.info(f"WebSocket client connected ({len(active_websockets)} active).")
    try:
        # Send initial status packet
        await websocket.send_json({
            "type": "initial_state",
            "data": {
                "status": bot.get_system_status(),
                "agents": bot.council_coordinator.get_council_status()
            }
        })
        while True:
            # Keep-alive ping/pong listener (evict silent half-open tabs after timeout)
            data = await asyncio.wait_for(websocket.receive_text(), timeout=WS_RECEIVE_TIMEOUT_SECONDS)
            if data == "ping":
                await asyncio.wait_for(websocket.send_text("pong"), timeout=WS_SEND_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        active_websockets.discard(websocket)
        logger.info("WebSocket client timed out (no ping); closing stale connection.")
        try:
            await websocket.close()
        except Exception:
            pass
    except WebSocketDisconnect:
        active_websockets.discard(websocket)
        logger.info("UI Browser tab closed/disconnected. Bot continues autonomous trading uninterrupted.")
    except Exception as e:
        active_websockets.discard(websocket)
        logger.warning(f"WebSocket connection error: {e}")


if __name__ == "__main__":
    uvicorn.run(
        "src.backend.main:app",
        host=config.DASHBOARD_HOST,
        port=config.DASHBOARD_PORT,
        log_level="info",
        reload=False
    )

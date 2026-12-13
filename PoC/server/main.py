"""
Servidor principal do PoC: recebe o microfone do Pi por WebSocket e devolve a fala.

    uv run uvicorn main:app --host 0.0.0.0 --port 8765
"""
import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect

import alarms
import config
import llm
import tts_client
from session import Session
from stt.base import load_engine

logging.basicConfig(level=logging.WARNING, format="%(asctime)s [%(name)s] %(message)s")
for name in ("main", "session", "stt", "llm", "music", "alarms"):
    logging.getLogger(name).setLevel(logging.INFO)
log = logging.getLogger("main")


class State:
    stt = None
    sessions: set[Session] = set()  # conexões abertas (os alarmes tocam em todas)


state = State()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    state.stt = await asyncio.to_thread(load_engine, config.STT_ENGINE)
    tts = await tts_client.health()
    if not tts.get("ok"):
        log.warning("Serviço de TTS indisponível em %s: %s", config.TTS_URL, tts)
    scheduler = asyncio.create_task(alarms.run_scheduler(lambda: list(state.sessions)))
    log.info("Servidor pronto em ws://%s:%d/ws (fuso %s)", config.HOST, config.PORT, config.TIMEZONE)
    yield
    scheduler.cancel()


app = FastAPI(lifespan=lifespan)


@app.get("/health")
async def health():
    return {
        "ok": state.stt is not None,
        "stt": config.STT_ENGINE,
        "llm": {"provider": config.LLM_PROVIDER, "model": llm.model_name()},
        "tts": await tts_client.health(),
    }


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    log.info("conexão de %s", ws.client)
    session = Session(ws, state.stt)
    state.sessions.add(session)
    try:
        await session.run()
    except WebSocketDisconnect:
        pass
    finally:
        state.sessions.discard(session)
        log.info("desconectado: %s", ws.client)

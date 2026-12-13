"""
Servidor principal do PoC: recebe o microfone do Pi (ou do PWA) por WebSocket e devolve a fala.
Também serve o PWA (web/) e a API dele (web_api.py), em http://:PORT e https://:HTTPS_PORT.

    uv run uvicorn main:app --host 0.0.0.0 --port 8765
"""
import asyncio
import logging
import mimetypes
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

import alarms
import config
import i18n
import llm
import tls
import tts_client
import web_api
from push import service as push
from session import Session
from stt.base import load_engine

logging.basicConfig(level=logging.WARNING, format="%(asctime)s [%(name)s] %(message)s")
for name in ("main", "session", "stt", "llm", "music", "alarms", "push", "tls", "i18n"):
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
    scheduler = asyncio.create_task(alarms.run_scheduler(lambda: list(state.sessions), push.notify_alarm))
    alarms.store.listeners.append(_broadcast_alarms)
    i18n.add_listener(_broadcast_language)
    proxy = await _start_https()
    log.info("Servidor pronto em ws://%s:%d/ws (fuso %s, idioma %s)", config.HOST, config.PORT, config.TIMEZONE,
             i18n.current())
    yield
    scheduler.cancel()
    alarms.store.listeners.remove(_broadcast_alarms)
    i18n.remove_listener(_broadcast_language)
    if proxy:
        proxy.close()


async def _start_https():
    if config.HTTPS_PORT <= 0:
        return None
    try:
        crt, key, names = await asyncio.to_thread(tls.ensure_certs, config.CERTS_DIR, config.HTTPS_HOSTS)
        proxy = await tls.start_proxy(config.HOST, config.HTTPS_PORT, config.PORT, crt, key)
    except Exception:  # noqa: BLE001 (sem HTTPS o Pi continua funcionando)
        log.exception("não consegui abrir o HTTPS na porta %d", config.HTTPS_PORT)
        return None
    ip = tls.lan_ip() or "localhost"
    log.info("PWA em https://%s:%d (CA para o celular: http://%s:%d/ca.crt)", ip, config.HTTPS_PORT, ip, config.PORT)
    return proxy


def _broadcast_alarms():
    """A lista de alarmes mudou (voz, API ou disparo): manda para todos os clientes (o Pi ignora)."""
    msg = {"type": "alarms", "items": web_api.alarms_json()}
    for session in list(state.sessions):
        if session.connected:
            session.spawn(session.send_json(msg))


def _broadcast_language(code: str):
    """O idioma mudou (voz ou PWA): o PWA troca a interface (o Pi ignora); a lista de alarmes vem junto porque
    o texto falado de cada alarme ("spoken") muda de idioma."""
    for session in list(state.sessions):
        if session.connected:
            session.spawn(session.send_json({"type": "language", "value": code}))
    _broadcast_alarms()


app = FastAPI(lifespan=lifespan)


@app.get("/health")
async def health():
    return {
        "ok": state.stt is not None,
        "stt": config.STT_ENGINE,
        "llm": {"provider": config.LLM_PROVIDER, "model": llm.model_name()},
        "language": i18n.current(),
        "tts": await tts_client.health(),
    }


app.include_router(web_api.router)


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


# por último: tudo que não é /ws, /health ou /api é o PWA
mimetypes.add_type("text/javascript", ".js")  # alguns Linux mapeiam .js para text/plain (quebra os módulos)
mimetypes.add_type("application/manifest+json", ".webmanifest")


class WebFiles(StaticFiles):
    def file_response(self, *args, **kwargs):
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "no-cache"  # revalida sempre (ETag): o app atualiza sozinho
        return resp


app.mount("/", WebFiles(directory=config.WEB_DIR, html=True), name="web")

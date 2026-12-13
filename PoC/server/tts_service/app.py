"""
Microserviço de TTS: Qwen3-TTS (clonagem da voz de referência) acelerado com
faster-qwen3-tts (CUDA graphs), com streaming do áudio durante a geração.

    uv run uvicorn app:app --host 127.0.0.1 --port 8766

POST /synthesize {"text": "...", "language": "pt"} -> corpo em streaming: PCM int16 mono little-endian;
                                    header X-Sample-Rate com a taxa de amostragem.
                                    language: pt | en | es (padrão pt).
GET  /health
"""
import asyncio
import logging
import os
import threading
import time
from contextlib import asynccontextmanager

import numpy as np
import torch
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from faster_qwen3_tts import FasterQwen3TTS
from pydantic import BaseModel

HERE = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(HERE, "..", ".env"))

TTS_MODEL = os.getenv("TTS_MODEL", "Qwen/Qwen3-TTS-12Hz-1.7B-Base")
TTS_VOICE = os.getenv("TTS_VOICE", "minnie")
# Passos do codec por chunk de streaming (12 ≈ 1s de áudio). Menor = primeiro áudio mais cedo.
TTS_CHUNK_STEPS = int(os.getenv("TTS_CHUNK_STEPS", "6"))
# Decodificação gulosa (sem sorteio): o tom da voz varia bem menos entre frases
# (medido: espalhamento do F0 entre frases 3,9 -> 2,3 semitons, sem perder inteligibilidade).
# Com TTS_DO_SAMPLE=true, valem a temperatura e o top_k abaixo.
TTS_DO_SAMPLE = os.getenv("TTS_DO_SAMPLE", "false").strip().lower() in ("1", "true", "yes")
TTS_TEMPERATURE = float(os.getenv("TTS_TEMPERATURE", "0.6"))
TTS_TOP_K = int(os.getenv("TTS_TOP_K", "30"))
# Seed fixa antes de cada geração (vazio = aleatório).
TTS_SEED = os.getenv("TTS_SEED", "42").strip()
# Idiomas (código do servidor -> idioma do Qwen3-TTS) e a instrução de estilo/dialeto de cada um
# (o modelo só conhece "Portuguese", sem distinguir PT-BR de PT-PT). TTS_INSTRUCT sem sufixo = português.
LANGUAGES = {
    "pt": (os.getenv("TTS_LANGUAGE", "Portuguese"), os.getenv(
        "TTS_INSTRUCT", "Fale em português brasileiro, com sotaque do Brasil, de forma alegre e natural.")),
    "en": ("English", os.getenv("TTS_INSTRUCT_EN", "Speak English in a cheerful, warm and natural way.")),
    "es": ("Spanish", os.getenv("TTS_INSTRUCT_ES", "Habla en español, de forma alegre, cálida y natural.")),
}

log = logging.getLogger("tts")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [tts] %(message)s")


class State:
    model: FasterQwen3TTS | None = None
    refs: dict[str, tuple[str, str]] = {}  # idioma -> (wav, texto) da voz de referência
    lock = threading.Lock()  # uma geração por vez (CUDA graphs com cache estático)


state = State()


def _ref(name: str) -> tuple[str, str] | None:
    wav, txt = (os.path.join(HERE, "voices", f"{name}_ref.{ext}") for ext in ("wav", "txt"))
    if not os.path.exists(wav) or not os.path.exists(txt):
        return None
    with open(txt, encoding="utf-8") as f:
        return wav, f.read().strip()


def load():
    default = _ref(TTS_VOICE)
    if default is None:
        raise RuntimeError(
            f"Voz de referência não encontrada (voices/{TTS_VOICE}_ref.wav). Rode: uv run python design_voice.py"
        )
    # voices/<voz>_<idioma>_ref.wav (opcional) dá um sotaque nativo; sem ela, a mesma voz clonada fala o idioma
    for lang in LANGUAGES:
        state.refs[lang] = _ref(f"{TTS_VOICE}_{lang}") or default
    log.info("Carregando %s...", TTS_MODEL)
    state.model = FasterQwen3TTS.from_pretrained(TTS_MODEL)
    log.info("Capturando CUDA graphs e aquecendo com a voz '%s' (~30s na primeira vez)...", TTS_VOICE)
    for lang, text in (("pt", "Olá, tudo bem?"), ("en", "Hi, how are you?"), ("es", "Hola, ¿qué tal?")):
        for _ in synth_stream(text, lang):
            pass
    log.info("TTS pronto (sample rate %d).", state.model.sample_rate)


def synth_stream(text: str, lang: str = "pt"):
    """Gera PCM int16 em pedaços conforme o modelo produz o áudio."""
    language, instruct = LANGUAGES[lang]
    ref_audio, ref_text = state.refs[lang]
    with state.lock:
        if TTS_SEED:
            torch.manual_seed(int(TTS_SEED))
        t0 = time.perf_counter()
        first = None
        total = 0
        for chunk, sr, _timing in state.model.generate_voice_clone_streaming(
            text=text,
            language=language,
            ref_audio=ref_audio,
            ref_text=ref_text,
            chunk_size=TTS_CHUNK_STEPS,
            temperature=TTS_TEMPERATURE,
            top_k=TTS_TOP_K,
            do_sample=TTS_DO_SAMPLE,
            instruct=instruct.strip() or None,
        ):
            if first is None:
                first = time.perf_counter() - t0
            pcm = (np.clip(chunk, -1.0, 1.0) * 32767).astype(np.int16)
            total += len(pcm)
            yield pcm.tobytes()
        dt = time.perf_counter() - t0
        audio_s = total / state.model.sample_rate
        log.info(
            "synth [%s]: 1º áudio %.0fms, total %.2fs p/ %.2fs de áudio (%.1fx tempo real): %s",
            lang, (first or 0) * 1000, dt, audio_s, audio_s / max(dt, 1e-6), text[:60],
        )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await asyncio.to_thread(load)
    yield


app = FastAPI(lifespan=lifespan)


class SynthRequest(BaseModel):
    text: str
    language: str = "pt"


@app.get("/health")
def health():
    return {"ok": state.model is not None, "model": TTS_MODEL, "voice": TTS_VOICE, "languages": list(LANGUAGES)}


@app.post("/synthesize")
def synthesize(req: SynthRequest):
    # Endpoint síncrono: o FastAPI itera o gerador numa threadpool, sem bloquear o loop.
    text = req.text.strip()
    if not text:
        raise HTTPException(400, "texto vazio")
    if req.language not in LANGUAGES:
        raise HTTPException(400, f"idioma desconhecido: {req.language} (use {', '.join(LANGUAGES)})")
    return StreamingResponse(
        synth_stream(text, req.language),
        media_type="application/octet-stream",
        headers={"X-Sample-Rate": str(state.model.sample_rate)},
    )

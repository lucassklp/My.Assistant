"""Cliente do microserviço de TTS (tts_service/app.py)."""
from typing import AsyncIterator

import httpx

import config
import i18n


async def synth_stream(text: str, language: str | None = None) -> AsyncIterator[tuple[int, bytes]]:
    """Gera (sample_rate, pcm_int16_bytes) conforme o TTS produz o áudio. language: "pt" | "en" | "es"."""
    timeout = httpx.Timeout(120.0, connect=3.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        body = {"text": text, "language": language or i18n.current()}
        async with client.stream("POST", f"{config.TTS_URL}/synthesize", json=body) as resp:
            resp.raise_for_status()
            sr = int(resp.headers["x-sample-rate"])
            carry = b""
            async for chunk in resp.aiter_bytes():
                data = carry + chunk
                cut = len(data) - (len(data) % 2)  # mantém alinhamento de amostras int16
                carry = data[cut:]
                if cut:
                    yield sr, data[:cut]


async def health() -> dict:
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            return (await client.get(f"{config.TTS_URL}/health")).json()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}

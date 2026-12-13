"""
LLM com streaming; devolve a resposta frase a frase para o TTS começar cedo.

Provedores (LLM_PROVIDER):
  ollama      -> Ollama local, /api/chat (NDJSON)
  openrouter  -> OpenRouter, /api/v1/chat/completions compatível com OpenAI (SSE)
"""
import json
import logging
import re
from typing import AsyncIterator

import httpx

import config

log = logging.getLogger("llm")

# fim de frase: . ! ? … seguidos de espaço/fim; ou quebra de linha
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+|\n+")
_MARKDOWN = re.compile(r"[*_#`>|]+")
_MIN_SENTENCE_CHARS = 12  # evita mandar fragmentos curtíssimos ("Sim.") isolados para o TTS


def _clean(text: str) -> str:
    text = _MARKDOWN.sub("", text)
    text = re.sub(r"^\s*[-•]\s+", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _pop_sentence(buffer: str) -> tuple[str | None, str]:
    """
    Tira a primeira frase completa do buffer. Frases muito curtas ("Claro!") são juntadas
    com a seguinte em vez de travar a divisão.
    """
    for m in _SENTENCE_END.finditer(buffer):
        if len(buffer[: m.start()].strip()) >= _MIN_SENTENCE_CHARS:
            return buffer[: m.start()], buffer[m.end() :]
    return None, buffer


# --- fontes de tokens -----------------------------------------------------------------
async def _ollama_tokens(client: httpx.AsyncClient, messages: list[dict]) -> AsyncIterator[str]:
    payload = {
        "model": config.OLLAMA_MODEL,
        "messages": messages,
        "stream": True,
        "think": False,
        "keep_alive": "30m",
    }
    async with client.stream("POST", f"{config.OLLAMA_URL}/api/chat", json=payload) as resp:
        if resp.status_code != 200:
            body = (await resp.aread()).decode(errors="replace")
            raise RuntimeError(f"Ollama HTTP {resp.status_code}: {body[:200]}")
        async for line in resp.aiter_lines():
            if not line:
                continue
            data = json.loads(line)
            if "error" in data:
                raise RuntimeError(data["error"])
            yield data.get("message", {}).get("content", "")
            if data.get("done"):
                return


async def _openrouter_tokens(client: httpx.AsyncClient, messages: list[dict]) -> AsyncIterator[str]:
    if not config.OPENROUTER_API_KEY:
        raise RuntimeError("OPENROUTER_API_KEY não configurada")
    if not config.OPENROUTER_MODEL:
        raise RuntimeError("OPENROUTER_MODEL não configurado (ex.: um ID de https://openrouter.ai/models)")
    payload = {"model": config.OPENROUTER_MODEL, "messages": messages, "stream": True}
    if config.OPENROUTER_REASONING_EFFORT:
        payload["reasoning"] = {"effort": config.OPENROUTER_REASONING_EFFORT, "exclude": True}
    headers = {"Authorization": f"Bearer {config.OPENROUTER_API_KEY}", "X-Title": "My.Assistant PoC"}
    url = f"{config.OPENROUTER_URL}/chat/completions"
    async with client.stream("POST", url, json=payload, headers=headers) as resp:
        if resp.status_code != 200:
            body = (await resp.aread()).decode(errors="replace")
            raise RuntimeError(f"OpenRouter HTTP {resp.status_code}: {body[:200]}")
        async for line in resp.aiter_lines():
            # SSE: "data: {...}"; linhas começando com ":" são keep-alive ("OPENROUTER PROCESSING")
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                return
            chunk = json.loads(data)
            if "error" in chunk:  # erro no meio do stream
                raise RuntimeError(chunk["error"].get("message", chunk["error"]))
            for choice in chunk.get("choices", []):
                yield (choice.get("delta") or {}).get("content") or ""


_PROVIDERS = {"ollama": _ollama_tokens, "openrouter": _openrouter_tokens}


def model_name() -> str:
    return config.OPENROUTER_MODEL if config.LLM_PROVIDER == "openrouter" else config.OLLAMA_MODEL


# --- divisão em frases ----------------------------------------------------------------
async def stream_sentences(messages: list[dict]) -> AsyncIterator[str]:
    """messages no formato chat (sem o system prompt, que é adicionado aqui)."""
    tokens = _PROVIDERS[config.LLM_PROVIDER]
    full = [{"role": "system", "content": config.SYSTEM_PROMPT}, *messages]
    buffer = ""
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=5.0)) as client:
            async for token in tokens(client, full):
                buffer += token
                # emite todas as frases completas que já estão no buffer
                while True:
                    sentence, buffer = _pop_sentence(buffer)
                    if sentence is None:
                        break
                    sentence = _clean(sentence)
                    if sentence:
                        yield sentence
    except Exception as exc:  # noqa: BLE001
        log.error("Falha no LLM (%s/%s): %s", config.LLM_PROVIDER, model_name(), exc)
        if not buffer.strip():
            yield config.LLM_FALLBACK_TEXT
            return
    tail = _clean(buffer)
    if tail:
        yield tail

"""
Máquina de estados de uma conexão (um Pi). Porta do fluxo de src/main.py +
src/dialogs/wake_up_word_dialog.py + src/dialogs/search_dialog.py:

  idle ──(wake word no parcial)──▶ listening ──(utterance final)──▶ thinking ──▶ speaking ──(playback_done)──▶ idle
                                       └──(timeout sem fala)──▶ idle

Half-duplex: em thinking/speaking o áudio recebido é descartado.
"""
import asyncio
import json
import logging
import time
from collections import deque

import numpy as np
import soxr
from fastapi import WebSocket

import config
import llm
import tts_client
from intents import find_wake_word, get_intent
from stt.base import SAMPLE_RATE, StreamingSession, StreamingSTT
from vad import Endpointer

log = logging.getLogger("session")

AUDIO_STATS_INTERVAL_S = 5.0


class Session:
    def __init__(self, ws: WebSocket, stt: StreamingSTT):
        self.ws = ws
        self.stt = stt
        self.state = "idle"
        self.endpointer = Endpointer()
        self.utt: StreamingSession | None = None
        self.woke_in_utt = False
        self.resampler: soxr.ResampleStream | None = None
        self.history: deque[dict] = deque(maxlen=8)  # últimas trocas, para perguntas de continuação
        self.listen_deadline = 0.0
        self.playback_done = asyncio.Event()
        self.response_task: asyncio.Task | None = None
        self.send_lock = asyncio.Lock()
        # diagnóstico do áudio recebido (logado a cada AUDIO_STATS_INTERVAL_S)
        self.stats_t0 = time.monotonic()
        self.stats_bytes = 0
        self.stats_peak = 0
        self.stats_sq = 0.0
        self.stats_n = 0

    # --- envio ------------------------------------------------------------------
    async def send_json(self, obj: dict):
        async with self.send_lock:
            await self.ws.send_text(json.dumps(obj, ensure_ascii=False))

    async def send_bytes(self, data: bytes):
        async with self.send_lock:
            await self.ws.send_bytes(data)

    async def set_state(self, state: str):
        if state != self.state:
            log.info("estado: %s -> %s", self.state, state)
        self.state = state
        await self.send_json({"type": "state", "value": state})

    # --- loop principal -----------------------------------------------------------
    async def run(self):
        await self.set_state("idle")
        timeout_task = asyncio.create_task(self._listen_timeout_loop())
        try:
            while True:
                msg = await self.ws.receive()
                if msg["type"] == "websocket.disconnect":
                    break
                if msg.get("text") is not None:
                    await self._on_control(json.loads(msg["text"]))
                elif msg.get("bytes") is not None:
                    await self._on_audio(msg["bytes"])
        finally:
            timeout_task.cancel()
            if self.response_task:
                self.response_task.cancel()
            if self.utt:
                await asyncio.to_thread(self.utt.finalize)

    async def _on_control(self, msg: dict):
        kind = msg.get("type")
        if kind == "hello":
            sr = int(msg.get("sample_rate", SAMPLE_RATE))
            self.resampler = soxr.ResampleStream(sr, SAMPLE_RATE, 1, dtype="float32") if sr != SAMPLE_RATE else None
            log.info("cliente conectado: %s", msg)
        elif kind == "playback_done":
            self.playback_done.set()

    # --- áudio do microfone -------------------------------------------------------
    def _audio_stats(self, raw: np.ndarray, nbytes: int):
        self.stats_bytes += nbytes
        if raw.size:
            self.stats_peak = max(self.stats_peak, int(np.abs(raw.astype(np.int32)).max()))
            self.stats_sq += float(np.square(raw.astype(np.float64)).sum())
            self.stats_n += raw.size
        elapsed = time.monotonic() - self.stats_t0
        if elapsed < AUDIO_STATS_INTERVAL_S:
            return
        rms = (self.stats_sq / max(self.stats_n, 1)) ** 0.5
        dbfs = 20 * np.log10(max(rms, 1) / 32768)
        log.info(
            "áudio recebido: %.1f KB/s | RMS %.0f dBFS | pico %d/32767 | estado %s%s",
            self.stats_bytes / 1024 / elapsed, dbfs, self.stats_peak, self.state,
            "  <-- silêncio total: mic mudo ou dispositivo errado?" if self.stats_peak < 50 else "",
        )
        self.stats_t0, self.stats_bytes, self.stats_peak, self.stats_sq, self.stats_n = time.monotonic(), 0, 0, 0.0, 0

    async def _on_audio(self, data: bytes):
        raw = np.frombuffer(data, dtype=np.int16)
        self._audio_stats(raw, len(data))
        if self.state not in ("idle", "listening"):
            return  # half-duplex
        pcm = raw.astype(np.float32) / 32768.0
        if self.resampler:
            pcm = self.resampler.resample_chunk(pcm)
        for kind, audio in self.endpointer.process(pcm):
            if kind == "start":
                self.utt = self.stt.start()
                self.woke_in_utt = False
                await self._feed(audio)
            elif kind == "audio" and self.utt:
                await self._feed(audio)
            elif kind == "end" and self.utt:
                utt, self.utt = self.utt, None
                final = await asyncio.to_thread(utt.finalize)
                await self._on_final(final)
            if self.state not in ("idle", "listening"):
                return  # uma resposta começou: descarta o resto

    async def _feed(self, audio: np.ndarray):
        partial = await asyncio.to_thread(self.utt.feed, audio)
        if not partial:
            return
        await self.send_json({"type": "partial", "text": partial})
        if self.state == "idle" and not self.woke_in_utt:
            found, _ = find_wake_word(partial)
            if found:
                self.woke_in_utt = True
                await self._wake()

    async def _wake(self):
        log.info("wake word detectada")
        await self.set_state("listening")
        await self.send_json({"type": "play_sound", "name": "confirm"})
        self.listen_deadline = time.monotonic() + config.LISTEN_TIMEOUT_S

    async def _on_final(self, text: str):
        text = text.strip()
        log.info("final: %r", text)
        await self.send_json({"type": "transcript", "text": text})
        if not text:
            return
        if self.state == "idle" or self.woke_in_utt:
            found, rest = find_wake_word(text)
            if not (found or self.woke_in_utt):
                return  # fala sem wake word: ignora
            if self.state == "idle":
                await self._wake()  # wake word só apareceu na final
            if rest:
                self._start_response(rest)  # "oi minnie, pesquise sobre a lua"
            else:
                self.listen_deadline = time.monotonic() + config.LISTEN_TIMEOUT_S
            return
        if self.state == "listening":
            self._start_response(text)

    async def _listen_timeout_loop(self):
        while True:
            await asyncio.sleep(0.5)
            if self.state == "listening" and self.utt is None and time.monotonic() > self.listen_deadline:
                log.info("timeout esperando comando")
                await self.set_state("idle")

    # --- resposta -----------------------------------------------------------------
    def _start_response(self, text: str):
        self.state = "thinking"  # imediato, para _on_audio parar de processar
        self.endpointer.reset()
        self.playback_done.clear()
        self.response_task = asyncio.create_task(self._respond(text))

    async def _respond(self, text: str):
        t0 = time.perf_counter()
        try:
            await self.set_state("thinking")
            intent = get_intent(text)
            # SEARCH e UNRECOGNIZED vão para o LLM com o texto original (com acentos);
            # outras intents (PLAY, RUN...) podem ganhar handlers próprios aqui no futuro.
            prompt = text
            log.info("comando: %r (intent %s)", text, intent.intent.name)
            self.history.append({"role": "user", "content": prompt})

            # LLM produz frases numa fila enquanto o TTS fala as anteriores
            sentences: asyncio.Queue[str | None] = asyncio.Queue()

            async def produce():
                try:
                    async for s in llm.stream_sentences(list(self.history)):
                        log.info("LLM (+%.2fs): %s", time.perf_counter() - t0, s)
                        await sentences.put(s)
                finally:
                    await sentences.put(None)

            producer = asyncio.create_task(produce())
            answer: list[str] = []
            first_audio = True
            done = False
            while not done and (sentence := await sentences.get()) is not None:
                # A 1ª frase vai sozinha (latência). Depois junta tudo que o LLM já
                # mandou num bloco só: menos emendas = voz mais consistente.
                if not first_audio:
                    while len(sentence) < config.TTS_GROUP_MAX_CHARS and not sentences.empty():
                        nxt = sentences.get_nowait()
                        if nxt is None:
                            done = True
                            break
                        sentence = f"{sentence} {nxt}"
                answer.append(sentence)
                started = False
                async for sr, pcm in tts_client.synth_stream(sentence):
                    if not started:
                        if first_audio:
                            log.info("1º áudio em %.2fs após o fim da fala", time.perf_counter() - t0)
                            await self.set_state("speaking")
                            first_audio = False
                        await self.send_json({"type": "audio_start", "sample_rate": sr})
                        started = True
                    await self.send_bytes(pcm)
                if started:
                    await self.send_json({"type": "audio_end"})
            await producer
            self.history.append({"role": "assistant", "content": " ".join(answer)})

            await self.send_json({"type": "response_end"})
            if not first_audio:
                try:
                    await asyncio.wait_for(self.playback_done.wait(), timeout=120)
                except asyncio.TimeoutError:
                    log.warning("cliente não confirmou o fim da reprodução")
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("erro ao responder")
        finally:
            if self.ws.client_state.name == "CONNECTED":
                self.endpointer.reset()
                self.utt = None
                await self.set_state("idle")

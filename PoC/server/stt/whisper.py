"""
Fallback: faster-whisper com pseudo-streaming. Os parciais são gerados retranscrevendo
o buffer da utterance a cada WHISPER_PARTIAL_INTERVAL_S; a final é uma transcrição completa.

Requer: uv sync --extra whisper
"""
import logging

import numpy as np

import config
import i18n
from stt.base import SAMPLE_RATE, StreamingSession, StreamingSTT

log = logging.getLogger("stt.whisper")


class WhisperSession(StreamingSession):
    def __init__(self, engine: "WhisperSTT", language: str):
        self.e = engine
        self.language = i18n.get(language).whisper
        self.buffer = np.zeros(0, dtype=np.float32)
        self.next_partial_at = int(config.WHISPER_PARTIAL_INTERVAL_S * SAMPLE_RATE)
        self.last_partial = ""

    def _transcribe(self, audio: np.ndarray) -> str:
        segments, _ = self.e.model.transcribe(
            audio, language=self.language, beam_size=1, vad_filter=False, condition_on_previous_text=False
        )
        return " ".join(s.text.strip() for s in segments).strip()

    def feed(self, audio: np.ndarray) -> str | None:
        self.buffer = np.concatenate([self.buffer, audio.astype(np.float32)])
        if len(self.buffer) < self.next_partial_at:
            return None
        self.next_partial_at = len(self.buffer) + int(config.WHISPER_PARTIAL_INTERVAL_S * SAMPLE_RATE)
        text = self._transcribe(self.buffer)
        if text and text != self.last_partial:
            self.last_partial = text
            return text
        return None

    def finalize(self) -> str:
        if len(self.buffer) < SAMPLE_RATE // 4:
            return ""
        return self._transcribe(self.buffer)


class WhisperSTT(StreamingSTT):
    name = "whisper"

    def __init__(self):
        from faster_whisper import WhisperModel

        log.info("Carregando faster-whisper %s (%s)...", config.WHISPER_MODEL, config.WHISPER_COMPUTE_TYPE)
        self.model = WhisperModel(
            config.WHISPER_MODEL, device=config.STT_DEVICE, compute_type=config.WHISPER_COMPUTE_TYPE
        )
        log.info("Whisper pronto.")

    def start(self, language: str = "pt") -> WhisperSession:
        return WhisperSession(self, language)

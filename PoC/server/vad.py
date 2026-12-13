"""Endpointing com Silero VAD: detecta início e fim de fala num fluxo PCM 16kHz."""
from collections import deque

import numpy as np
import torch
from silero_vad import VADIterator, load_silero_vad

import config
from stt.base import SAMPLE_RATE

FRAME = 512  # tamanho de janela exigido pelo Silero a 16kHz (32ms)


class Endpointer:
    """
    process(audio) devolve uma lista de eventos, em ordem:
      ("start", audio_pre_roll)  início de fala (inclui ~300ms anteriores, para não cortar a 1ª sílaba)
      ("audio", audio)           áudio durante a fala
      ("end", None)              fim de fala (após VAD_MIN_SILENCE_MS de silêncio)
    """

    def __init__(self):
        self.model = load_silero_vad()
        self.vad = VADIterator(
            self.model,
            threshold=config.VAD_THRESHOLD,
            sampling_rate=SAMPLE_RATE,
            min_silence_duration_ms=config.VAD_MIN_SILENCE_MS,
            speech_pad_ms=config.VAD_SPEECH_PAD_MS,
        )
        self.pending = np.zeros(0, dtype=np.float32)
        self.pre_roll: deque[np.ndarray] = deque(maxlen=10)  # 10 x 32ms
        self.in_speech = False

    def reset(self):
        self.vad.reset_states()
        self.pending = np.zeros(0, dtype=np.float32)
        self.pre_roll.clear()
        self.in_speech = False

    def process(self, audio: np.ndarray) -> list[tuple[str, np.ndarray | None]]:
        events: list[tuple[str, np.ndarray | None]] = []
        self.pending = np.concatenate([self.pending, audio])
        n = len(self.pending) // FRAME
        for i in range(n):
            frame = self.pending[i * FRAME : (i + 1) * FRAME]
            result = self.vad(torch.from_numpy(frame), return_seconds=False)
            if result and "start" in result and not self.in_speech:
                self.in_speech = True
                pre = np.concatenate(list(self.pre_roll) + [frame])
                self.pre_roll.clear()
                events.append(("start", pre))
                continue
            if self.in_speech:
                events.append(("audio", frame))
                if result and "end" in result:
                    self.in_speech = False
                    events.append(("end", None))
            else:
                self.pre_roll.append(frame)
        self.pending = self.pending[n * FRAME :]
        # agrupa frames de áudio consecutivos para reduzir chamadas ao STT
        merged: list[tuple[str, np.ndarray | None]] = []
        for ev in events:
            if ev[0] == "audio" and merged and merged[-1][0] == "audio":
                merged[-1] = ("audio", np.concatenate([merged[-1][1], ev[1]]))
            else:
                merged.append(ev)
        return merged

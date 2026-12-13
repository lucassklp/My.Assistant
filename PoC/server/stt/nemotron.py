"""
STT em streaming real com NVIDIA Nemotron 3.5 ASR Streaming (FastConformer-RNNT cache-aware),
via transformers>=5.13.

Como funciona: `model.generate` roda numa thread recebendo um *gerador* de chunks de mel.
O gerador bloqueia numa fila que é alimentada com o áudio do microfone conforme ele chega;
o encoder processa só o chunk novo (reaproveitando o cache) e cada token emitido pelo decoder
RNN-T chega no `_TokenCollector`, que mantém o texto parcial.
"""
import logging
import queue
import re
import threading

import numpy as np
import torch
from transformers import AutoModelForRNNT, AutoProcessor
from transformers.generation.streamers import BaseStreamer

import config
import i18n
from stt.base import SAMPLE_RATE, StreamingSession, StreamingSTT

log = logging.getLogger("stt.nemotron")

_LANG_TAG = re.compile(r"\s*<[a-z]{2,3}(-[A-Z]{2})?>\s*")
_END = object()


class _TokenCollector(BaseStreamer):
    def __init__(self, processor):
        self.processor = processor
        self.skip = {processor.blank_token_id, processor.tokenizer.pad_token_id}
        self.ids: list[int] = []
        self.text = ""
        self.lock = threading.Lock()

    def put(self, value):
        new = [int(t) for t in value.reshape(-1).tolist() if int(t) not in self.skip]
        if not new:
            return
        with self.lock:
            self.ids.extend(new)
            text = self.processor.decode(self.ids, skip_special_tokens=True)
            self.text = _LANG_TAG.sub(" ", text).strip()

    def end(self):
        pass


class NemotronSession(StreamingSession):
    def __init__(self, engine: "NemotronSTT", language: str):
        self.e = engine
        self.locale = i18n.get(language).stt
        self.prompt_ids = engine.prompt_ids(self.locale)
        self.buffer = np.zeros(0, dtype=np.float32)
        self.mel_idx = None  # índice (em frames de mel) do próximo chunk; None = primeiro chunk ainda não saiu
        self.chunks: queue.Queue = queue.Queue()
        self.collector = _TokenCollector(engine.processor)
        self.last_partial = ""
        self.error: Exception | None = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    # --- thread de decodificação -------------------------------------------------
    def _features(self):
        while True:
            item = self.chunks.get()
            if item is _END:
                return
            yield item

    def _run(self):
        e = self.e
        try:
            gen = self._features()
            with torch.inference_mode():
                e.model.generate(
                    input_features=gen,
                    prompt_ids=self.prompt_ids,
                    num_lookahead_tokens=e.lookahead,
                    streamer=self.collector,
                )
        except Exception as exc:  # noqa: BLE001
            self.error = exc
            log.exception("Erro no streaming do Nemotron")

    # --- produção de chunks ------------------------------------------------------
    def _mel(self, audio: np.ndarray, first: bool, n_frames: int) -> torch.Tensor:
        e = self.e
        feats = e.processor(
            audio,
            sampling_rate=SAMPLE_RATE,
            is_streaming=True,
            is_first_audio_chunk=first,
            language=self.locale,
            return_tensors="pt",
        ).input_features[:, :n_frames, :]
        return feats.to(e.model.device, dtype=e.model.dtype)

    def _emit_ready_chunks(self):
        e = self.e
        p = e.processor
        hop, n_fft = p.feature_extractor.hop_length, p.feature_extractor.n_fft
        if self.mel_idx is None:
            n = p.num_samples_first_audio_chunk
            if len(self.buffer) < n:
                return
            self.chunks.put(self._mel(self.buffer[:n], True, p.num_mel_frames_first_audio_chunk))
            self.mel_idx = p.num_mel_frames_first_audio_chunk
        while True:
            start = self.mel_idx * hop - n_fft // 2
            end = start + p.num_samples_per_audio_chunk
            if end > len(self.buffer):
                return
            self.chunks.put(self._mel(self.buffer[start:end], False, p.num_mel_frames_per_audio_chunk))
            self.mel_idx += p.num_mel_frames_per_audio_chunk

    def feed(self, audio: np.ndarray) -> str | None:
        self.buffer = np.concatenate([self.buffer, audio.astype(np.float32)])
        self._emit_ready_chunks()
        text = self.collector.text
        if text and text != self.last_partial:
            self.last_partial = text
            return text
        return None

    def finalize(self) -> str:
        p = self.e.processor
        # Silêncio suficiente para completar o chunk atual e cobrir o lookahead do encoder.
        pad = p.num_samples_first_audio_chunk + 2 * p.num_samples_per_audio_chunk
        self.buffer = np.concatenate([self.buffer, np.zeros(pad, dtype=np.float32)])
        self._emit_ready_chunks()
        self.chunks.put(_END)
        self.thread.join(timeout=10)
        if self.error:
            log.error("Transcrição incompleta: %s", self.error)
        return self.collector.text


class NemotronSTT(StreamingSTT):
    name = "nemotron"

    def __init__(self):
        dtype = getattr(torch, config.NEMOTRON_DTYPE)
        log.info("Carregando %s (%s, %s)...", config.NEMOTRON_MODEL, config.STT_DEVICE, config.NEMOTRON_DTYPE)
        self.processor = AutoProcessor.from_pretrained(config.NEMOTRON_MODEL)
        self.model = AutoModelForRNNT.from_pretrained(
            config.NEMOTRON_MODEL, dtype=dtype, device_map=config.STT_DEVICE
        ).eval()
        self.lookahead = config.NEMOTRON_LOOKAHEAD
        self.processor.set_num_lookahead_tokens(self.lookahead)
        self._prompt_ids: dict[str, torch.Tensor] = {}
        for lang in i18n.LANGUAGES.values():  # valida os locales já na carga
            self.prompt_ids(lang.stt)
        log.info(
            "Nemotron pronto: idiomas=%s, latência de chunk=%dms",
            ", ".join(sorted(self._prompt_ids)),
            self.processor.streaming_latency_ms,
        )

    def prompt_ids(self, locale: str) -> torch.Tensor:
        if locale not in self._prompt_ids:
            self._prompt_ids[locale] = self.processor._resolve_prompt_ids(locale, 1).to(self.model.device)
        return self._prompt_ids[locale]

    def start(self, language: str = "pt") -> NemotronSession:
        return NemotronSession(self, language)

"""Interface comum dos motores de STT em streaming."""
from abc import ABC, abstractmethod

import numpy as np

SAMPLE_RATE = 16000


class StreamingSession(ABC):
    """Uma utterance: start (implícito na criação) -> feed... -> finalize. O idioma é fixo na utterance."""

    @abstractmethod
    def feed(self, audio: np.ndarray) -> str | None:
        """Recebe áudio float32 mono 16kHz. Retorna o texto parcial se ele mudou, senão None."""

    @abstractmethod
    def finalize(self) -> str:
        """Encerra a utterance e retorna a transcrição final."""


class StreamingSTT(ABC):
    """Motor carregado uma vez (modelo na GPU); cria uma sessão por utterance."""

    name: str = "base"

    @abstractmethod
    def start(self, language: str = "pt") -> StreamingSession:
        """language: código do i18n ("pt", "en", "es")."""


def load_engine(name: str) -> StreamingSTT:
    if name == "nemotron":
        from stt.nemotron import NemotronSTT

        return NemotronSTT()
    if name == "whisper":
        from stt.whisper import WhisperSTT

        return WhisperSTT()
    raise ValueError(f"STT_ENGINE desconhecido: {name}")

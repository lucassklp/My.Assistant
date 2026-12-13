"""
Alarmes e agendamentos: lista persistida em JSON (sobrevive a reinícios do servidor), o agendador
que dispara na hora certa e a musiquinha que toca no Pi.

A lista é do servidor, não da conexão: um alarme dispara em todos os clientes conectados. Se nenhum
estiver conectado na hora, ele espera até ALARM_MISSED_GRACE_S por um cliente e depois é descartado.
"""
import asyncio
import json
import logging
import os
import time
import uuid
from dataclasses import asdict, dataclass
from typing import Awaitable, Callable, Iterable

import numpy as np

import config

log = logging.getLogger("alarms")

SCHEDULER_TICK_S = 0.25


@dataclass
class Alarm:
    id: str
    at: float  # epoch (UTC)
    label: str = ""  # o compromisso ("reunião com o João"); "" = só alarme
    created: float = 0.0


class AlarmStore:
    def __init__(self, path: str):
        self.path = path
        self.alarms: list[Alarm] = []
        self.listeners: list[Callable[[], None]] = []  # chamados quando a lista muda (o PWA mostra a lista)
        self._load()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                self.alarms = [Alarm(**a) for a in json.load(f)]
        except FileNotFoundError:
            self.alarms = []
        except (OSError, ValueError, TypeError) as exc:
            log.error("não consegui ler %s (%s): começando sem alarmes", self.path, exc)
            self.alarms = []
        self.alarms.sort(key=lambda a: a.at)
        if self.alarms:
            log.info("%d alarme(s) carregado(s) de %s", len(self.alarms), self.path)

    def _save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = f"{self.path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump([asdict(a) for a in self.alarms], f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)
        for listener in self.listeners:
            try:
                listener()
            except Exception:  # noqa: BLE001
                log.exception("erro num listener dos alarmes")

    def add(self, at: float, label: str = "") -> Alarm:
        alarm = Alarm(uuid.uuid4().hex[:8], at, label, time.time())
        self.alarms.append(alarm)
        self.alarms.sort(key=lambda a: a.at)
        self._save()
        log.info("alarme criado: %s", alarm)
        return alarm

    def pending(self) -> list[Alarm]:
        return list(self.alarms)

    def get(self, alarm_id: str) -> Alarm | None:
        return next((a for a in self.alarms if a.id == alarm_id), None)

    def remove(self, alarms: Iterable[Alarm]):
        ids = {a.id for a in alarms}
        if ids:
            self.alarms = [a for a in self.alarms if a.id not in ids]
            self._save()

    def cancel(self, which: str) -> list[Alarm]:
        """which: "next" (o próximo a tocar) | "last" (o criado por último) | "all"."""
        if not self.alarms:
            return []
        if which == "all":
            removed = list(self.alarms)
        elif which == "last":
            removed = [max(self.alarms, key=lambda a: a.created)]
        else:
            removed = [self.alarms[0]]
        self.remove(removed)
        log.info("alarme(s) cancelado(s): %s", removed)
        return removed


store = AlarmStore(config.ALARMS_FILE)


async def run_scheduler(get_targets: Callable[[], list], on_due: Callable[[Alarm], Awaitable] | None = None):
    """
    Dispara os alarmes vencidos: chama target.ring_alarm(alarm) em cada cliente conectado.
    on_due(alarm) (o push notification) roda uma vez por alarme, na hora, mesmo sem cliente conectado.
    """
    notified: set[str] = set()
    tasks: set[asyncio.Task] = set()
    while True:
        await asyncio.sleep(SCHEDULER_TICK_S)
        now = time.time()
        due = [a for a in store.pending() if a.at <= now]
        notified &= {a.id for a in due}
        for alarm in due:
            if on_due and alarm.id not in notified:
                notified.add(alarm.id)
                task = asyncio.create_task(on_due(alarm))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
        if not due:
            continue
        targets = get_targets()
        if targets:
            store.remove(due)
            for alarm in due:
                log.info("alarme disparou: %s (atraso %.1fs, %d cliente(s))", alarm, now - alarm.at, len(targets))
                for target in targets:
                    target.ring_alarm(alarm)
            continue
        missed = [a for a in due if now - a.at > config.ALARM_MISSED_GRACE_S]
        if missed:
            log.warning("alarme(s) perdido(s), nenhum cliente conectado: %s", missed)
            store.remove(missed)


# --- musiquinha -------------------------------------------------------------------------------
# Caixinha de música em dó maior, 4 compassos de 8 colcheias (None = pausa), com um baixo por meio compasso.
_MELODY = [
    "C5", "E5", "G5", "E5", "C6", "G5", "E5", "G5",
    "F5", "A5", "C6", "A5", "G5", "E5", "C5", "E5",
    "D5", "F5", "A5", "F5", "B5", "G5", "D5", "G5",
    "C6", "G5", "E5", "G5", "C6", None, None, None,
]
_BASS = ["C3", "C3", "F3", "C3", "D3", "G3", "C3", "C3"]
_SEMITONES = {"C": -9, "D": -7, "E": -5, "F": -4, "G": -2, "A": 0, "B": 2}
_sound_cache: dict[tuple[int, float, float], bytes] = {}


def _freq(note: str) -> float:
    return 440.0 * 2 ** ((_SEMITONES[note[0]] + 12 * (int(note[1]) - 4)) / 12)


def _bell(freq: float, length: int, sr: int, decay: float) -> np.ndarray:
    t = np.arange(length) / sr
    tone = np.sin(2 * np.pi * freq * t) + 0.35 * np.sin(2 * np.pi * 2 * freq * t) + 0.1 * np.sin(2 * np.pi * 3 * freq * t)
    env = np.exp(-t * decay) * np.minimum(t / 0.005, 1.0)  # ataque de 5ms (sem estalo) e decaimento de sino
    return tone * env


def alarm_pcm(sr: int) -> bytes:
    """A musiquinha (ALARM_DURATION_S, PCM int16 mono a sr Hz)."""
    key = (sr, config.ALARM_DURATION_S, config.ALARM_VOLUME)
    if key in _sound_cache:
        return _sound_cache[key]
    total = int(sr * config.ALARM_DURATION_S)
    step = int(total / len(_MELODY))  # a melodia ocupa a duração toda
    out = np.zeros(total + sr * 2)
    ring = int(sr * 1.2)
    for i, note in enumerate(_MELODY):
        if note:
            out[i * step:i * step + ring] += _bell(_freq(note), ring, sr, 4.0)
    half_bar = step * 4
    for i, note in enumerate(_BASS):
        length = int(half_bar * 1.5)
        out[i * half_bar:i * half_bar + length] += 0.5 * _bell(_freq(note), length, sr, 2.0)
    out = out[:total]
    fade = min(int(sr * 0.5), total)
    out[-fade:] *= np.linspace(1, 0, fade)
    out *= config.ALARM_VOLUME / max(np.abs(out).max(), 1e-9)
    pcm = (np.clip(out, -1, 1) * 32767).astype(np.int16).tobytes()
    _sound_cache[key] = pcm
    return pcm

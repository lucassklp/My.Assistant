"""
Máquina de estados de uma conexão (um Pi). Porta do fluxo de src/main.py +
src/dialogs/wake_up_word_dialog.py + src/dialogs/search_dialog.py:

  idle ──(wake word)──▶ listening ──(utterance final)──▶ thinking ──▶ speaking ──(playback_done)──▶ listening
                            ▲   └──(silêncio)──▶ idle                                              │
                            └────────────── modo conversa: sem wake word ──────────────────────────┘
                                                  (a LLM marca o fim com [FIM] ──▶ idle)

  "toca xyz": thinking (busca no YouTube) ──▶ speaking ("Vou tocar ...") ──▶ playing ──(fim/stop)──▶ idle
  Em playing o mic fica aberto só para a wake word: ela abaixa a música (duck) e vai para listening;
  "para" encerra a música, "abaixa o volume para 30" muda o volume e a música continua, outro comando
  troca a música pela resposta, silêncio volta para playing.

  "abaixa o volume para 30": o servidor manda set_volume, o cliente aplica no mixer do Pi e devolve
  {"type":"volume"} com o valor final; a Minnie confirma em voz alta (já no volume novo, com o número
  por extenso). "Fica muda" fala antes de zerar; "volta o som" restaura o último volume antes do mudo.

  "que horas são?" / "que dia é hoje?": resposta fixa, sem LLM (a LLM também recebe a data/hora atual).
  "alarme em 10 minutos" / "agende X na quarta às 10h": timeparse.py entende (ou a LLM, se ele não
  entender), alarms.py guarda e dispara. Na hora, a musiquinha toca como uma "música" (kind "alarm"):
  estado playing, "Oi Minnie, para" / Enter / botão param, e qualquer outro pedido também a interrompe.
  Se ela estiver pensando/falando, o alarme espera a resposta terminar; música tocando é parada.

  "Oi Minnie, troca para espanhol": i18n.set_language muda o idioma de todos os clientes (STT, voz, LLM,
  respostas fixas e o PWA, que recebe {"type":"language"}) e a confirmação já sai no idioma novo.
  O idioma vale a partir da próxima utterance: a que está em andamento termina no idioma antigo.

Half-duplex: em thinking/speaking o áudio recebido é descartado.

PWA (web/): "listen" (botão de falar) faz o mesmo que a wake word; "text" é um comando digitado.
O servidor manda "say" com o texto de cada fala, e "alarms" quando a lista de alarmes muda.
"""
import asyncio
import json
import logging
import time
from collections import deque
from datetime import datetime

import numpy as np
import soxr
from fastapi import WebSocket

import alarms
import config
import i18n
import llm
import music
import timeparse
import tts_client
from intents import Intent, find_wake_word, get_intent, normalize, say_number
from stt.base import SAMPLE_RATE, StreamingSession, StreamingSTT
from vad import Endpointer

log = logging.getLogger("session")

AUDIO_STATS_INTERVAL_S = 5.0
NOISE_MAX_CHARS = 2  # em conversa, utterances desse tamanho ("é", "ah", "hm") são tratadas como ruído
MIC_STATES = ("idle", "listening", "playing")  # estados em que o áudio do mic é processado
MUSIC_BLOCK_S = 0.1  # tamanho de cada bloco de música enviado ao cliente
MUSIC_FIRST_PCM_TIMEOUT_S = 30.0
VOLUME_REPLY_TIMEOUT_S = 3.0


class Session:
    def __init__(self, ws: WebSocket, stt: StreamingSTT):
        self.ws = ws
        self.stt = stt
        self.state = "idle"
        self.endpointer = Endpointer()
        self.utt: StreamingSession | None = None
        self.utt_t0 = 0.0
        self.woke_in_utt = False
        self.resampler: soxr.ResampleStream | None = None
        self.history: deque[dict] = deque(maxlen=config.CONVERSATION_MAX_MESSAGES)  # da conversa atual
        self.in_conversation = False
        self.listen_deadline = 0.0
        self.playback_done = asyncio.Event()
        self.response_task: asyncio.Task | None = None
        self.music_task: asyncio.Task | None = None
        self.music_ducked = False
        self.music_kind = "music"  # o que music_task toca: "music" | "alarm"
        self.awaiting_music_query = False  # "toca" sem nome: a próxima fala é a música
        self.awaiting_alarm: tuple[str, str] | None = None  # "agende X" sem quando: (pedido, compromisso)
        self.volume: int | None = None  # volume de saída do cliente (0-100), se ele informar
        self.volume_reply: asyncio.Future | None = None
        self.unmute_volume = config.VOLUME_UNMUTE_DEFAULT  # último volume > 0, para "volta o som"
        self.background: set[asyncio.Task] = set()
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

    def spawn(self, coro) -> asyncio.Task:
        """Tarefa em segundo plano da sessão (fica referenciada até terminar)."""
        task = asyncio.create_task(coro)
        self.background.add(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task):
        self.background.discard(task)
        if not task.cancelled() and (exc := task.exception()) and self.connected:
            log.error("erro numa tarefa da sessão: %r", exc)

    @property
    def connected(self) -> bool:
        return self.ws.client_state.name == "CONNECTED"

    @property
    def music_active(self) -> bool:
        return self.music_task is not None and not self.music_task.done()

    @property
    def alarm_ringing(self) -> bool:
        return self.music_active and self.music_kind == "alarm"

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
            for task in (self.response_task, self.music_task):
                if task:
                    task.cancel()
            if self.utt:
                await asyncio.to_thread(self.utt.finalize)

    async def _on_control(self, msg: dict):
        kind = msg.get("type")
        if kind == "hello":
            sr = int(msg.get("sample_rate", SAMPLE_RATE))
            self.resampler = soxr.ResampleStream(sr, SAMPLE_RATE, 1, dtype="float32") if sr != SAMPLE_RATE else None
            self._track_volume(msg.get("volume"))
            log.info("cliente conectado: %s", msg)
            await self.send_json({"type": "language", "value": i18n.current()})
        elif kind == "volume":  # resposta a set_volume
            if msg.get("ok", True):
                self._track_volume(msg.get("value"))
            if self.volume_reply and not self.volume_reply.done():
                self.volume_reply.set_result(msg)
        elif kind == "playback_done":
            self.playback_done.set()
        elif kind == "listen":  # botão de falar do PWA: o mesmo que a wake word
            if self.state in ("idle", "playing"):
                await self._wake()
            elif self.state == "listening":
                await self.send_json({"type": "play_sound", "name": "confirm"})
                self._renew_deadline()
        elif kind == "text":  # comando digitado no PWA
            await self._on_text(str(msg.get("text", "")).strip())
        elif kind == "stop_music":  # Enter / botão no cliente
            if self.music_active:
                log.info("%s parado pelo cliente", "alarme" if self.alarm_ringing else "música")
                await self._stop_music()
                self._end_conversation("música parada")
                if self.state in MIC_STATES:
                    await self.set_state("idle")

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
        if self.state not in MIC_STATES:
            return  # half-duplex
        pcm = raw.astype(np.float32) / 32768.0
        if self.resampler:
            pcm = self.resampler.resample_chunk(pcm)
        for kind, audio in self.endpointer.process(pcm):
            if kind == "start":
                self.utt = self.stt.start(i18n.current())
                self.utt_t0 = time.monotonic()
                self.woke_in_utt = False
                await self._feed(audio)
            elif kind == "audio" and self.utt:
                await self._feed(audio)
                if (
                    self.state == "playing" and self.utt and not self.woke_in_utt
                    and time.monotonic() - self.utt_t0 > config.MUSIC_WAKE_MAX_UTT_S
                ):
                    self._discard_utt()  # a música (cantoria) virou uma utterance sem fim
            elif kind == "end" and self.utt:
                utt, self.utt = self.utt, None
                final = await asyncio.to_thread(utt.finalize)
                await self._on_final(final)
            if self.state not in MIC_STATES:
                return  # uma resposta começou: descarta o resto

    def _discard_utt(self):
        utt, self.utt = self.utt, None
        self.endpointer.reset()
        self.spawn(asyncio.to_thread(utt.finalize))  # libera a thread do STT

    async def _feed(self, audio: np.ndarray):
        partial = await asyncio.to_thread(self.utt.feed, audio)
        if not partial:
            return
        if self.state != "playing":  # com música, os parciais são só a letra
            await self.send_json({"type": "partial", "text": partial})
        if self.state in ("idle", "playing") and not self.woke_in_utt:
            found, _ = find_wake_word(partial)
            if found:
                self.woke_in_utt = True
                await self._wake()

    async def _wake(self):
        log.info("wake word detectada: conversa iniciada%s", " (com música tocando)" if self.music_active else "")
        self.in_conversation = True
        self.history.clear()
        if self.music_active and not self.music_ducked:
            self.music_ducked = True
            await self.send_json({"type": "duck", "value": config.MUSIC_DUCK_GAIN})
        await self.set_state("listening")
        await self.send_json({"type": "play_sound", "name": "confirm"})
        self._renew_deadline()

    async def _on_final(self, text: str):
        text = text.strip()
        log.info("final: %r", text)
        if self.state != "playing" or self.woke_in_utt:
            await self.send_json({"type": "transcript", "text": text})
        if not text:
            return
        found, rest = find_wake_word(text)
        if self.state in ("idle", "playing") or self.woke_in_utt:
            if not (found or self.woke_in_utt):
                return  # fala (ou letra da música) sem wake word: ignora
            if self.state in ("idle", "playing"):
                await self._wake()  # wake word só apareceu na final
            if rest:
                await self._command(rest)  # "oi minnie, pesquise sobre a lua"
            else:
                self._renew_deadline()
            return
        if self.state != "listening":
            return
        if found:  # "Oi Minnie" repetido no meio da conversa: usa só o resto
            text = rest
            if not text:
                await self.send_json({"type": "play_sound", "name": "confirm"})
                self._renew_deadline()
                return
        if len(normalize(text).replace(" ", "")) <= NOISE_MAX_CHARS:
            log.info("ignorado (ruído?): %r", text)
            return
        await self._command(text)

    async def _on_text(self, text: str):
        if not text or self.state not in MIC_STATES:
            return
        log.info("texto: %r", text)
        if self.utt:
            self._discard_utt()
        self.endpointer.reset()
        await self.send_json({"type": "transcript", "text": text})
        if not self.in_conversation:
            self.in_conversation = True
            self.history.clear()
        await self._command(text)

    async def _command(self, text: str):
        if self.music_active:
            intent = get_intent(text, i18n.current())
            if intent.matches(Intent.VOLUME):
                await self._volume_during_music(intent)
                return
            ringing = self.alarm_ringing
            await self._stop_music()
            # com o alarme tocando, "desliga o alarme" só o silencia (não cancela o próximo)
            if intent.matches(Intent.STOP) or (
                ringing and intent.matches(Intent.ALARM_CANCEL) and intent.parameters[0] != "all"
            ):
                log.info("%s parado por voz: %r", "alarme" if ringing else "música", text)
                self._end_conversation("música parada")
                await self.set_state("idle")
                return
        self._start_response(text)

    def _renew_deadline(self):
        timeout = config.CONVERSATION_SILENCE_TIMEOUT_S if self.history else config.LISTEN_TIMEOUT_S
        self.listen_deadline = time.monotonic() + timeout if timeout > 0 else float("inf")

    def _end_conversation(self, reason: str):
        if self.in_conversation:
            log.info("conversa encerrada (%s)", reason)
        self.in_conversation = False
        self.awaiting_music_query = False
        self.awaiting_alarm = None
        self.history.clear()

    async def _listen_timeout_loop(self):
        while True:
            await asyncio.sleep(0.5)
            if self.state == "listening" and self.utt is None and time.monotonic() > self.listen_deadline:
                self._end_conversation("silêncio")
                if self.music_active:  # ninguém pediu nada: a música volta ao volume normal
                    self.music_ducked = False
                    await self.send_json({"type": "duck", "value": 1.0})
                    await self.set_state("playing")
                else:
                    await self.set_state("idle")

    # --- resposta -----------------------------------------------------------------
    def _start_response(self, text: str):
        self.state = "thinking"  # imediato, para _on_audio parar de processar
        self.endpointer.reset()
        self.playback_done.clear()
        self.response_task = asyncio.create_task(self._respond(text))

    async def _respond(self, text: str):
        t0 = time.perf_counter()
        flags: dict = {}
        next_state = "idle"  # listening = continua a conversa; playing = música começou
        try:
            await self.set_state("thinking")
            lang = i18n.current()
            intent = get_intent(text, lang)
            log.info("comando [%s]: %r (intent %s)", lang, text, intent.intent.name)
            awaiting_alarm, self.awaiting_alarm = self.awaiting_alarm, None
            if self.awaiting_music_query and intent.intent not in (Intent.PLAY, Intent.VOLUME):
                self.awaiting_music_query = False
                next_state = await self._play(text, text, t0)  # resposta a "Qual música você quer ouvir?"
            elif awaiting_alarm and intent.matches(Intent.UNRECOGNIZED):  # resposta a "Para quando?"
                next_state = await self._set_alarm(text, "answer", flags, t0, awaiting_alarm)
            elif intent.matches(Intent.LANGUAGE):
                next_state = await self._switch_language(text, intent.parameters[0], flags, t0)
            elif intent.matches(Intent.TIME):
                next_state = await self._tell_time(text, intent.parameters[0], flags, t0)
            elif intent.matches(Intent.ALARM):
                next_state = await self._set_alarm(text, intent.parameters[0], flags, t0)
            elif intent.matches(Intent.ALARM_LIST):
                next_state = await self._list_alarms(text, t0)
            elif intent.matches(Intent.ALARM_CANCEL):
                next_state = await self._cancel_alarms(text, intent.parameters[0], flags, t0)
            elif intent.matches(Intent.PLAY):
                next_state = await self._play(text, intent.parameters[0] if intent.parameters else "", t0)
            elif intent.matches(Intent.VOLUME):
                next_state = await self._change_volume(text, intent.parameters[0] if intent.parameters else "", flags, t0)
            else:
                # SEARCH e UNRECOGNIZED vão para o LLM com o texto original (com acentos)
                next_state = await self._answer_llm(text, flags, t0)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("erro ao responder")
        finally:
            if self.connected:
                self.endpointer.reset()
                self.utt = None
                if next_state == "listening":
                    self._renew_deadline()
                    await self.set_state("listening")
                elif next_state == "playing":
                    self._end_conversation("música")
                    await self.set_state("playing")
                else:
                    self._end_conversation("despedida" if flags.get("end") else flags.get("end_reason", "erro"))
                    await self.set_state("idle")

    async def _tts_to_client(self, text: str, t0: float, first_audio: bool) -> bool:
        """Sintetiza e manda uma fala; devolve o novo first_audio (False depois do 1º áudio)."""
        await self.send_json({"type": "say", "text": text})  # o PWA mostra o que ela fala
        started = False
        async for sr, pcm in tts_client.synth_stream(text):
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
        return first_audio

    async def _finish_reply(self, first_audio: bool):
        """Fim da resposta falada: espera o cliente terminar de tocar."""
        await self.send_json({"type": "response_end"})
        if not first_audio:
            try:
                await asyncio.wait_for(self.playback_done.wait(), timeout=120)
            except asyncio.TimeoutError:
                log.warning("cliente não confirmou o fim da reprodução")

    async def _say(self, text: str, t0: float) -> None:
        """Resposta curta e fixa (sem LLM), registrada no histórico."""
        self.history.append({"role": "assistant", "content": text})
        await self._finish_reply(await self._tts_to_client(text, t0, True))

    async def _answer_llm(self, text: str, flags: dict, t0: float) -> str:
        self.history.append({"role": "user", "content": text})

        # LLM produz frases numa fila enquanto o TTS fala as anteriores
        sentences: asyncio.Queue[str | None] = asyncio.Queue()

        async def produce():
            try:
                async for s in llm.stream_sentences(list(self.history), flags):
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
            first_audio = await self._tts_to_client(sentence, t0, first_audio)
        await producer
        self.history.append({"role": "assistant", "content": " ".join(answer)})
        await self._finish_reply(first_audio)
        return "listening" if self.in_conversation and not flags.get("end") else "idle"

    # --- volume -------------------------------------------------------------------
    def _track_volume(self, value):
        if value is None:
            return
        self.volume = int(value)
        if self.volume > 0:
            self.unmute_volume = self.volume

    def _volume_message(self, param: str) -> dict:
        """param da intent VOLUME: "30", "+", "-", "unmute" ou "?" (ver intents.parse_volume)."""
        if param in ("+", "-"):
            return {"type": "set_volume", "delta": config.VOLUME_STEP if param == "+" else -config.VOLUME_STEP}
        if param == "?":
            return {"type": "set_volume", "delta": 0}  # não muda nada; o cliente responde o valor atual
        if param == "unmute":
            return {"type": "set_volume", "value": self.unmute_volume}
        return {"type": "set_volume", "value": int(param)}

    async def _request_volume(self, param: str) -> int | None:
        """Manda set_volume e espera o cliente responder; devolve o volume final ou None."""
        self.volume_reply = asyncio.get_running_loop().create_future()
        try:
            await self.send_json(self._volume_message(param))
            reply = await asyncio.wait_for(self.volume_reply, timeout=VOLUME_REPLY_TIMEOUT_S)
        except asyncio.TimeoutError:
            reply = {"ok": False, "error": "o cliente não respondeu (versão antiga?)"}
        finally:
            self.volume_reply = None
        if not reply.get("ok", True) or reply.get("value") is None:
            log.error("falha no volume (%s): %s", param, reply.get("error"))
            return None
        log.info("volume: %s -> %s%% (%s)", param, reply["value"], reply.get("backend", "?"))
        return int(reply["value"])

    async def _change_volume(self, text: str, param: str, flags: dict, t0: float) -> str:
        self.history.append({"role": "user", "content": text})
        if not param:
            await self._say(i18n.t("VOLUME_ASK_TEXT"), t0)
            return "listening" if self.in_conversation else "idle"
        if param == "0":
            await self._say(i18n.t("VOLUME_MUTE_TEXT"), t0)  # antes de zerar, senão ninguém ouve
        value = await self._request_volume(param)
        if value is None:
            await self._say(i18n.t("VOLUME_ERROR_TEXT"), t0)
            return "idle"
        if param == "?":
            reply = "VOLUME_QUERY_TEXT"
        elif param == "0":
            reply = ""
        elif value >= 100:
            reply = "VOLUME_MAX_TEXT"
        else:
            reply = "VOLUME_DONE_TEXT"
        if reply:  # por extenso: o TTS lê mal os dígitos
            await self._say(i18n.t(reply, value=say_number(value, i18n.current())), t0)
        flags["end_reason"] = "volume ajustado"
        return "idle"  # comando resolvido: não fica esperando outra fala

    async def _volume_during_music(self, intent):
        """Com música tocando não há fala (ela se misturaria à música): só aplica e volta a tocar."""
        param = intent.parameters[0] if intent.parameters else ""
        if param and param != "?":
            log.info("volume com música tocando: %s", param)
            # sem esperar a resposta do cliente: estamos dentro do loop que a receberia
            await self.send_json(self._volume_message(param))
        else:
            log.info("pedido de volume sem valor com música tocando: ignorado (%r)", intent.utterance)
        self.endpointer.reset()
        self._end_conversation("volume ajustado")
        if self.music_ducked:
            self.music_ducked = False
            await self.send_json({"type": "duck", "value": 1.0})
        await self.set_state("playing")

    # --- idioma -------------------------------------------------------------------
    async def _switch_language(self, text: str, code: str, flags: dict, t0: float) -> str:
        """"troca para espanhol": muda o idioma de todos (main.py avisa os clientes) e confirma no idioma novo."""
        changed = i18n.set_language(code)
        self.history.clear()  # a conversa até aqui estava no idioma antigo
        self.history.append({"role": "user", "content": text})
        await self._say(i18n.t("LANGUAGE_CHANGED_TEXT" if changed else "LANGUAGE_SAME_TEXT", code), t0)
        flags["end_reason"] = "idioma trocado"
        return "idle"

    # --- horas e alarmes -----------------------------------------------------------
    async def _tell_time(self, text: str, what: str, flags: dict, t0: float) -> str:
        self.history.append({"role": "user", "content": text})
        await self._say(timeparse.say_date() if what == "date" else timeparse.say_time(), t0)
        flags["end_reason"] = "horas informadas"
        return "idle"

    async def _set_alarm(
        self, text: str, kind: str, flags: dict, t0: float, pending: tuple[str, str] | None = None
    ) -> str:
        """
        kind: "alarm" | "schedule" | "remind" | "maybe" (só é alarme se tiver quando; senão vai para a LLM)
        | "answer" (resposta a "Para quando?"; pending = (pedido original, compromisso)).
        """
        ref = timeparse.now()
        lang = i18n.current()
        parsed = timeparse.parse(text, ref, lang)
        if parsed.when is None and kind == "maybe":  # "me lembra quem foi Pelé"
            if lang == "pt":
                return await self._answer_llm(text, flags, t0)
            # em inglês/espanhol o parser local só entende durações: "remind me tomorrow at 10" vai para a LLM
            when, label = await llm.extract_datetime(text, lang)
            if when is None:
                return await self._answer_llm(text, flags, t0)
            parsed = timeparse.Parsed(when, label)
        self.history.append({"role": "user", "content": text})
        label = (pending[1] if pending else "") or parsed.label
        when, relative = parsed.when, parsed.relative
        if when is None:
            # o parser local não entendeu: a LLM tenta ("no fim de semana que vem de tarde")
            request = f"{pending[0]} — {text}" if pending else text
            when, llm_label = await llm.extract_datetime(request, lang)
            log.info("LLM: %s, %r (+%.2fs)", when, llm_label, time.perf_counter() - t0)
            label = (pending[1] if pending else "") or llm_label
            relative = None
            if when is None and kind == "answer":  # "deixa pra lá": a LLM conversa normalmente
                self.history.pop()
                return await self._answer_llm(text, flags, t0)
            if when is None:
                self.awaiting_alarm = pending or (text, label)
                self.in_conversation = True
                await self._say(i18n.t("ALARM_ASK_TEXT"), t0)
                return "listening"
        if parsed.past or when <= ref:
            await self._say(i18n.t("ALARM_PAST_TEXT"), t0)
            return "listening" if self.in_conversation else "idle"

        alarms.store.add(when.timestamp(), label)
        if relative is not None and relative < 6 * 3600:
            duration = timeparse.say_duration(relative, lang)
            reply = (i18n.t("ALARM_SCHEDULED_RELATIVE_TEXT", label=label, duration=duration) if label
                     else i18n.t("ALARM_SET_RELATIVE_TEXT", duration=duration))
        else:
            spoken = timeparse.say_when(when, ref, lang)
            reply = (i18n.t("ALARM_SCHEDULED_TEXT", label=label, when=spoken) if label
                     else i18n.t("ALARM_SET_TEXT", when=spoken))
        await self._say(reply, t0)
        flags["end_reason"] = "alarme criado"
        return "idle"

    @staticmethod
    def _describe_alarm(alarm: alarms.Alarm, ref) -> str:
        spoken = timeparse.say_when(datetime.fromtimestamp(alarm.at, timeparse.TZ), ref)
        return i18n.t("ALARM_ITEM_LABEL", label=alarm.label, when=spoken) if alarm.label else i18n.t(
            "ALARM_ITEM", when=spoken)

    @staticmethod
    def _count(n: int) -> str:
        """Quantidade de alarmes por extenso ("alarma" é feminino em espanhol: "dos alarmas", "veintiuna")."""
        lang = i18n.current()
        return say_number(n, lang, feminine=lang == "es")

    async def _list_alarms(self, text: str, t0: float) -> str:
        self.history.append({"role": "user", "content": text})
        pending = alarms.store.pending()
        if not pending:
            await self._say(i18n.t("ALARM_NONE_TEXT"), t0)
        else:
            ref = timeparse.now()
            n = len(pending)
            items = [self._describe_alarm(a, ref) for a in pending[:5]]
            if n > 5:
                items.append(i18n.t("ALARM_LIST_MORE", n=self._count(n - 5)))
            count = i18n.t("ALARM_COUNT_ONE") if n == 1 else i18n.t("ALARM_COUNT_MANY", n=self._count(n))
            await self._say(i18n.t("ALARM_LIST_TEXT", count=count, items="; ".join(items)), t0)
        return "listening" if self.in_conversation else "idle"  # dá para emendar "cancela o próximo"

    async def _cancel_alarms(self, text: str, which: str, flags: dict, t0: float) -> str:
        self.history.append({"role": "user", "content": text})
        removed = alarms.store.cancel(which)
        if not removed:
            await self._say(i18n.t("ALARM_NONE_TEXT"), t0)
        else:
            alarm = removed[0]
            if len(removed) > 1:
                what = i18n.t("ALARM_CANCELED_MANY", n=self._count(len(removed)))
            elif alarm.label:
                what = self._describe_alarm(alarm, timeparse.now())
            else:
                spoken = timeparse.say_when(datetime.fromtimestamp(alarm.at, timeparse.TZ), timeparse.now())
                what = i18n.t("ALARM_CANCELED_ONE", when=spoken)
            await self._say(i18n.t("ALARM_CANCELED_TEXT", what=what), t0)
        flags["end_reason"] = "alarme cancelado"
        return "idle"

    def ring_alarm(self, alarm: alarms.Alarm):
        """Chamado pelo agendador (alarms.run_scheduler) na hora do alarme."""
        self.spawn(self._ring(alarm))

    async def _ring(self, alarm: alarms.Alarm):
        while self.connected and self.state not in MIC_STATES:  # pensando/falando: espera a resposta acabar
            await asyncio.sleep(0.2)
        if not self.connected:
            return
        self.state = "playing"  # imediato, para nenhuma resposta começar no meio
        log.info("tocando alarme: %s", alarm.label or alarm.id)
        if self.music_active:
            await self._stop_music()
        if self.utt:
            self._discard_utt()
        self.endpointer.reset()
        self._end_conversation("alarme")
        q: asyncio.Queue = asyncio.Queue()
        q.put_nowait(None)
        self.music_ducked = False
        self.music_kind = "alarm"
        pcm = alarms.alarm_pcm(config.MUSIC_SAMPLE_RATE)
        self.music_task = asyncio.create_task(
            self._stream_music(f"alarme {alarm.label or alarm.id}", pcm, q, None, kind="alarm")
        )
        await self.set_state("playing")

    # --- música -------------------------------------------------------------------
    async def _play(self, text: str, query: str, t0: float) -> str:
        self.history.append({"role": "user", "content": text})
        keep = "listening" if self.in_conversation else "idle"
        if not query:
            self.awaiting_music_query = True
            await self._say(i18n.t("MUSIC_ASK_TEXT"), t0)
            return keep

        track = await asyncio.to_thread(music.search, query)
        if not track:
            log.info("música não encontrada: %r (+%.2fs)", query, time.perf_counter() - t0)
            await self._say(i18n.t("MUSIC_NOT_FOUND_TEXT"), t0)
            return keep
        title = music.spoken_title(track.title)
        log.info("música: %r -> %s %r (+%.2fs)", query, track.id, track.title, time.perf_counter() - t0)

        # download/decodificação começam já, em paralelo com o anúncio
        pcm_q: asyncio.Queue = asyncio.Queue()
        producer = asyncio.create_task(self._fill_music(track, pcm_q))
        try:
            announce = i18n.t("MUSIC_ANNOUNCE_TEXT", title=title)
            self.history.append({"role": "assistant", "content": announce})
            first_audio = await self._tts_to_client(announce, t0, True)
            first = await asyncio.wait_for(pcm_q.get(), timeout=MUSIC_FIRST_PCM_TIMEOUT_S)
            if not isinstance(first, bytes):
                raise first if isinstance(first, Exception) else RuntimeError("música vazia")
        except Exception as exc:  # noqa: BLE001
            producer.cancel()
            if isinstance(exc, asyncio.CancelledError):
                raise
            log.error("falha ao tocar %s: %s", track.id, exc)
            await self._say(i18n.t("MUSIC_ERROR_TEXT"), t0)
            return keep
        log.info("1º PCM da música em %.2fs após o fim da fala%s", time.perf_counter() - t0,
                 "" if first_audio is False else " (anúncio sem áudio)")
        self.music_ducked = False
        self.music_kind = "music"
        self.music_task = asyncio.create_task(self._stream_music(track.id, first, pcm_q, producer))
        return "playing"

    async def _fill_music(self, track: music.Track, q: asyncio.Queue):
        """Lê o PCM na velocidade máxima (o download não fica preso ao ritmo da reprodução)."""
        try:
            async for pcm in music.stream_pcm(track):
                q.put_nowait(pcm)
            q.put_nowait(None)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            q.put_nowait(exc)

    async def _stream_music(
        self, name: str, first: bytes, q: asyncio.Queue, producer: asyncio.Task | None, kind: str = "music"
    ):
        """Toca o PCM da fila (até None) no cliente, em tempo real. Também usado pela musiquinha do alarme."""
        sr = config.MUSIC_SAMPLE_RATE
        block = int(sr * MUSIC_BLOCK_S) * 2
        finished = False
        try:
            await self.send_json({"type": "audio_start", "sample_rate": sr, "kind": kind})
            t_start, sent_s, buf, item = time.monotonic(), 0.0, b"", first

            async def send_paced(piece: bytes):
                # manda em tempo real, no máximo MUSIC_LEAD_S adiantado (parar/abaixar responde rápido)
                nonlocal t_start, sent_s
                ahead = sent_s - (time.monotonic() - t_start)
                if ahead < 0:  # o download atrasou: recomeça o relógio
                    t_start = time.monotonic() - sent_s
                elif ahead > config.MUSIC_LEAD_S:
                    await asyncio.sleep(ahead - config.MUSIC_LEAD_S)
                await self.send_bytes(piece)
                sent_s += len(piece) / 2 / sr

            while item is not None:
                if isinstance(item, Exception):
                    raise item
                buf += item
                while len(buf) >= block:
                    piece, buf = buf[:block], buf[block:]
                    await send_paced(piece)
                item = await q.get()
            if buf:
                await send_paced(buf)
            await self.send_json({"type": "audio_end"})
            self.playback_done.clear()
            await self.send_json({"type": "response_end"})
            try:
                await asyncio.wait_for(self.playback_done.wait(), timeout=config.MUSIC_LEAD_S + 15)
            except asyncio.TimeoutError:
                log.warning("cliente não confirmou o fim da música")
            finished = True
            log.info("%s terminou: %s (%.0fs)", kind, name, sent_s)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.error("erro durante %s %s: %s", kind, name, exc)
            await self.send_json({"type": "stop_audio"})
            finished = True
        finally:
            if producer:
                producer.cancel()
            if finished and self.connected:
                if self.music_ducked:
                    self.music_ducked = False
                    await self.send_json({"type": "duck", "value": 1.0})
                if self.state == "playing":
                    await self.set_state("idle")

    async def _stop_music(self):
        task, self.music_task = self.music_task, None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self.music_ducked = False
        await self.send_json({"type": "stop_audio"})

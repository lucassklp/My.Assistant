"""
Cliente do PoC (roda no Raspberry Pi, ou no PC para teste).

Só captura o microfone e toca o áudio: todo o processamento (VAD, STT, LLM, TTS, música) é feito
no servidor do PC. Half-duplex: o microfone só é enviado nos estados idle/listening/playing.

Enter no terminal ou o botão do ReSpeaker (GPIO17) param a música.

    python client.py --server ws://192.168.1.229:8765/ws
    python client.py --list-devices
"""
import argparse
import asyncio
import json
import os
import queue
import sys
import threading
import time
import wave

import numpy as np
import sounddevice as sd
import websockets

HERE = os.path.dirname(os.path.abspath(__file__))
RESPEAKER_BUTTON_GPIO = 17  # botão do ReSpeaker 2-Mic Pi HAT


class Player:
    """
    Thread de reprodução: toca PCM int16 mono de uma fila, reabrindo o stream se a taxa mudar.
    music_gain é aplicado só aos blocos de música (o servidor abaixa a música enquanto ouve um comando).
    """

    def __init__(self, device):
        self.device = device
        self.q: queue.Queue = queue.Queue()
        self.stream: sd.RawOutputStream | None = None
        self.stream_sr = None  # taxa com que o stream foi aberto
        self.music_gain = 1.0
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def play(self, pcm: bytes, sr: int, music: bool = False):
        self.q.put(("music" if music else "pcm", pcm, sr))

    def mark(self, callback):
        """callback() é chamado quando tudo que foi enfileirado antes terminar de tocar."""
        self.q.put(("mark", callback, None))

    def flush(self):
        with self.q.mutex:
            self.q.queue.clear()

    def _open(self, sr: int):
        if self.stream:
            self.stream.stop()
            self.stream.close()
        try:
            self.stream = sd.RawOutputStream(samplerate=sr, channels=1, dtype="int16", device=self.device)
            self.stream_sr = sr
        except sd.PortAudioError:
            # o dispositivo não aceita essa taxa: abre na taxa padrão e reamostra
            dev_sr = int(sd.query_devices(self.device, "output")["default_samplerate"])
            self.stream = sd.RawOutputStream(samplerate=dev_sr, channels=1, dtype="int16", device=self.device)
            self.stream_sr = dev_sr
        self.stream.start()
        self.src_sr = sr

    def _run(self):
        while True:
            kind, a, sr = self.q.get()
            if kind == "mark":
                if self.stream:
                    time.sleep(self.stream.latency)  # deixa o buffer do dispositivo esvaziar
                a()
                continue
            if self.stream is None or getattr(self, "src_sr", None) != sr:
                self._open(sr)
            data = a
            if kind == "music" and self.music_gain != 1.0:
                data = (np.frombuffer(a, dtype=np.int16) * self.music_gain).astype(np.int16).tobytes()
            if self.stream_sr != sr:
                x = np.frombuffer(data, dtype=np.int16).astype(np.float32)
                n = int(len(x) * self.stream_sr / sr)
                data = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.int16).tobytes()
            self.stream.write(data)


def load_wav(path: str) -> tuple[bytes, int]:
    with wave.open(path, "rb") as w:
        sr, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        frames = w.readframes(w.getnframes())
    if width == 3:  # 24-bit: fica com os 2 bytes mais significativos de cada amostra
        b = np.frombuffer(frames, dtype=np.uint8).reshape(-1, 3)
        x = (b[:, 1].astype(np.uint16) | (b[:, 2].astype(np.uint16) << 8)).view(np.int16)
    else:
        x = np.frombuffer(frames, dtype={1: np.uint8, 2: np.int16, 4: np.int32}[width])
    if width == 1:
        x = ((x.astype(np.int16) - 128) << 8)
    elif width == 4:
        x = (x >> 16).astype(np.int16)
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1).astype(np.int16)
    return x.astype(np.int16).tobytes(), sr


class Client:
    def __init__(self, args):
        self.args = args
        self.player = Player(args.output_device)
        self.confirm = load_wav(os.path.join(HERE, "confirm.wav"))
        in_info = sd.query_devices(args.input_device, "input")
        self.samplerate = args.samplerate or int(in_info["default_samplerate"])
        self.blocksize = int(self.samplerate * args.block_ms / 1000)
        # criada dentro do loop em _bind_loop(): no Python 3.9 (Pi) uma asyncio.Queue criada fora
        # do loop em execução fica presa a outro loop e o await nunca recebe o áudio do microfone.
        self.mic_q = None
        self.channels = args.channels
        self.state = "idle"
        self.loop: asyncio.AbstractEventLoop | None = None
        self.ws = None
        self.audio_music = False  # o áudio atual (desde o último audio_start) é música
        self.drop_audio = False  # parada local: ignora o resto da música até o próximo audio_start
        self.level = 0.0  # RMS do último bloco (0..1), para o --meter
        print(
            f"Microfone: [{in_info['index']}] {in_info['name']} @ {self.samplerate}Hz, "
            f"{self.channels} canal(is) (máx {in_info['max_input_channels']}), blocos de {args.block_ms}ms"
        )

    def _mic_callback(self, indata, frames, time_info, status):
        if status:
            print(f"\n[mic] {status}", file=sys.stderr)
        x = np.frombuffer(indata, dtype=np.int16)
        if self.channels > 1:  # downmix para mono
            x = x.reshape(-1, self.channels).mean(axis=1).astype(np.int16)
        self.level = float(np.sqrt(np.mean(np.square(x.astype(np.float32))))) / 32768 if x.size else 0.0
        self.loop.call_soon_threadsafe(self._enqueue_mic, x.tobytes())

    def _enqueue_mic(self, data: bytes):
        if self.mic_q is None:
            return
        if self.mic_q.full():
            self.mic_q.get_nowait()  # descarta o mais antigo em vez de acumular atraso
        self.mic_q.put_nowait(data)

    @property
    def mic_open(self) -> bool:
        return self.state in ("idle", "listening", "playing")

    # --- parar a música (Enter / botão) -------------------------------------------
    def request_stop(self, source: str):
        """Chamado de outras threads (stdin, GPIO)."""
        if self.loop:
            self.loop.call_soon_threadsafe(self._stop_local, source)

    def _stop_local(self, source: str):
        if not self.audio_music or self.ws is None:
            return  # nada tocando: o botão/Enter não faz nada
        print(f"\n[{source}] parando a música", flush=True)
        self.drop_audio = True
        self.player.flush()
        self.player.music_gain = 1.0
        asyncio.ensure_future(self.ws.send(json.dumps({"type": "stop_music"})))

    def _start_stop_inputs(self):
        if sys.stdin and sys.stdin.isatty():
            def read_enter():
                for _ in sys.stdin:
                    self.request_stop("enter")
            threading.Thread(target=read_enter, daemon=True).start()
            print("Enter para a música.")
        pin = self.args.button_gpio
        if pin is None or pin < 0:
            return
        try:
            from gpiozero import Button
        except ImportError:
            if self.args.button_gpio_explicit:
                print(f"gpiozero não instalado: botão GPIO{pin} desativado.", file=sys.stderr)
            return
        try:
            self.button = Button(pin)  # pull-up interno; o botão do ReSpeaker liga o pino ao GND
            self.button.when_pressed = lambda: self.request_stop("botão")
            print(f"Botão GPIO{pin} para a música.")
        except Exception as exc:  # noqa: BLE001 (sem GPIO: PC, permissão...)
            print(f"Botão GPIO{pin} indisponível: {exc}", file=sys.stderr)

    async def _send_mic(self, ws):
        while True:
            data = await self.mic_q.get()
            if self.mic_open:
                await ws.send(data)

    async def _receive(self, ws):
        async for msg in ws:
            if isinstance(msg, bytes):
                if not self.drop_audio:
                    self.player.play(msg, self.audio_sr, music=self.audio_music)
                continue
            m = json.loads(msg)
            kind = m.get("type")
            if kind == "state":
                self.state = m["value"]
                print(f"\n[{self.state}]", flush=True)
            elif kind == "partial":
                print(f"\r  … {m['text'][-100:]}", end="", flush=True)
            elif kind == "transcript":
                print(f"\r  > {m['text']}", flush=True)
            elif kind == "play_sound" and m.get("name") == "confirm":
                self.player.play(*self.confirm)
            elif kind == "audio_start":
                self.audio_sr = int(m["sample_rate"])
                self.audio_music = m.get("kind") == "music"
                self.drop_audio = False
            elif kind == "duck":
                self.player.music_gain = float(m["value"])
            elif kind == "stop_audio":
                self.player.flush()
                self.player.music_gain = 1.0
                self.audio_music = False
            elif kind == "response_end":
                if self.drop_audio:
                    continue  # música parada aqui: o servidor não espera playback_done
                loop = asyncio.get_running_loop()
                self.player.mark(
                    lambda: asyncio.run_coroutine_threadsafe(ws.send(json.dumps({"type": "playback_done"})), loop)
                )

    def _bind_loop(self):
        self.loop = asyncio.get_running_loop()
        self.mic_q = asyncio.Queue(maxsize=50)

    def _open_mic(self):
        return sd.RawInputStream(
            samplerate=self.samplerate,
            blocksize=self.blocksize,
            dtype="int16",
            channels=self.channels,
            device=self.args.input_device,
            callback=self._mic_callback,
        )

    async def meter(self):
        """Mostra o nível do microfone ao vivo, sem conectar no servidor."""
        self._bind_loop()
        print("Fale perto do microfone (Ctrl+C para sair). Silêncio total = mic mudo/dispositivo errado.")
        with self._open_mic():
            while True:
                await asyncio.sleep(0.1)
                while not self.mic_q.empty():
                    self.mic_q.get_nowait()
                db = 20 * np.log10(max(self.level, 1e-6))
                bar = "#" * int(max(0, db + 60) / 60 * 50)
                print(f"\r{db:6.1f} dBFS |{bar:<50}|", end="", flush=True)

    async def run(self):
        self._bind_loop()
        self.audio_sr = 24000
        self._start_stop_inputs()
        with self._open_mic():
            backoff = 1
            while True:
                try:
                    print(f"Conectando em {self.args.server}...")
                    async with websockets.connect(self.args.server, max_size=None, ping_interval=20) as ws:
                        backoff = 1
                        self.ws = ws
                        print("Conectado. Diga a wake word!")
                        await ws.send(json.dumps({"type": "hello", "sample_rate": self.samplerate, "channels": 1}))
                        sender = asyncio.create_task(self._send_mic(ws))
                        try:
                            await self._receive(ws)
                        finally:
                            sender.cancel()
                except (OSError, websockets.ConnectionClosed, websockets.InvalidHandshake) as exc:
                    print(f"\nConexão perdida/indisponível ({exc}). Tentando de novo em {backoff}s...")
                self.state = "idle"
                self.ws = None
                self.audio_music = self.drop_audio = False
                self.player.flush()
                self.player.music_gain = 1.0
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)


def parse_device(value):
    if value is None:
        return None
    return int(value) if value.isdigit() else value


def main():
    parser = argparse.ArgumentParser(description="Cliente de voz do My.Assistant (PoC)")
    parser.add_argument("--server", default=os.getenv("ASSISTANT_SERVER", "ws://192.168.1.229:8765/ws"))
    parser.add_argument("--input-device", type=parse_device, default=os.getenv("ASSISTANT_INPUT_DEVICE"))
    parser.add_argument("--output-device", type=parse_device, default=os.getenv("ASSISTANT_OUTPUT_DEVICE"))
    parser.add_argument("--samplerate", type=int, default=None, help="Taxa do microfone (padrão: a do dispositivo)")
    parser.add_argument("--block-ms", type=int, default=64)
    parser.add_argument("--channels", type=int, default=int(os.getenv("ASSISTANT_INPUT_CHANNELS", "1")),
                        help="Canais capturados do mic (ex.: 2 para o ReSpeaker direto no hw); é feito downmix p/ mono")
    parser.add_argument(
        "--button-gpio", type=int, default=None,
        help=f"GPIO do botão que para a música (padrão: {RESPEAKER_BUTTON_GPIO}, o do ReSpeaker, se o gpiozero "
             "estiver instalado; -1 desliga). Env: ASSISTANT_BUTTON_GPIO",
    )
    parser.add_argument("--list-devices", action="store_true")
    parser.add_argument("--meter", action="store_true", help="Só mostra o nível do microfone (diagnóstico)")
    args = parser.parse_args()
    if args.button_gpio is None and os.getenv("ASSISTANT_BUTTON_GPIO"):
        args.button_gpio = int(os.environ["ASSISTANT_BUTTON_GPIO"])
    args.button_gpio_explicit = args.button_gpio is not None
    if args.button_gpio is None:
        args.button_gpio = RESPEAKER_BUTTON_GPIO
    if args.list_devices:
        print(sd.query_devices())
        return
    try:
        client = Client(args)
        asyncio.run(client.meter() if args.meter else client.run())
    except KeyboardInterrupt:
        print("\nConcluído")


if __name__ == "__main__":
    main()

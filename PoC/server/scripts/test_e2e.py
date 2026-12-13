"""
Teste ponta a ponta sem microfone: simula o Pi enviando áudio em tempo real pelo WebSocket.

    # usa o próprio TTS para gerar a fala de entrada
    uv run python scripts/test_e2e.py --say "Oi Minnie, qual é a capital da França?"
    # ou um arquivo gravado
    uv run python scripts/test_e2e.py --wav minha_fala.wav

Salva a resposta em out_e2e.wav e imprime a linha do tempo dos eventos.
"""
import argparse
import asyncio
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402
import soxr  # noqa: E402
import websockets  # noqa: E402

import tts_client  # noqa: E402

SR = 16000
BLOCK = int(SR * 0.064)


async def make_input(args) -> np.ndarray:
    if args.wav:
        audio, sr = sf.read(args.wav, dtype="float32", always_2d=True)
        audio = audio.mean(axis=1)
    else:
        chunks, sr = [], 24000
        async for sr, pcm in tts_client.synth_stream(args.say):
            chunks.append(np.frombuffer(pcm, dtype=np.int16))
        audio = np.concatenate(chunks).astype(np.float32) / 32768
    if sr != SR:
        audio = soxr.resample(audio, sr, SR)
    return audio


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", default="ws://127.0.0.1:8765/ws")
    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument("--say")
    g.add_argument("--wav")
    parser.add_argument("--out", default="out_e2e.wav")
    args = parser.parse_args()

    speech = await make_input(args)
    # 1s de silêncio antes e 3s depois (para o VAD fechar a utterance)
    audio = np.concatenate([np.zeros(SR), speech, np.zeros(SR * 3)])
    pcm = (audio * 32767).astype(np.int16).tobytes()
    print(f"Entrada: {len(speech) / SR:.2f}s de fala")

    received: list[np.ndarray] = []
    out_sr = 24000
    t0 = time.perf_counter()
    speech_end = (SR + len(speech)) / SR

    def ts():
        return f"[{time.perf_counter() - t0:6.2f}s]"

    async with websockets.connect(args.server, max_size=None) as ws:
        await ws.send(json.dumps({"type": "hello", "sample_rate": SR, "channels": 1}))
        state = {"open": True}

        async def sender():
            for i in range(0, len(pcm), BLOCK * 2):
                if state["open"]:
                    await ws.send(pcm[i : i + BLOCK * 2])
                await asyncio.sleep(0.064)

        send_task = asyncio.create_task(sender())
        first_audio = None
        async for msg in ws:
            if isinstance(msg, bytes):
                if first_audio is None:
                    first_audio = time.perf_counter() - t0
                    print(f"{ts()} 1º áudio da resposta ({first_audio - speech_end:.2f}s após o fim da fala)")
                received.append(np.frombuffer(msg, dtype=np.int16))
                continue
            m = json.loads(msg)
            if m["type"] == "partial":
                print(f"{ts()} parcial: {m['text']}")
            elif m["type"] == "state":
                state["open"] = m["value"] in ("idle", "listening")
                print(f"{ts()} estado: {m['value']}")
            elif m["type"] == "audio_start":
                out_sr = m["sample_rate"]
            elif m["type"] in ("transcript", "play_sound"):
                print(f"{ts()} {m}")
            elif m["type"] == "response_end":
                print(f"{ts()} fim da resposta")
                await ws.send(json.dumps({"type": "playback_done"}))
                break
        send_task.cancel()

    if received:
        out = np.concatenate(received)
        sf.write(args.out, out, out_sr)
        print(f"Resposta: {len(out) / out_sr:.2f}s de áudio salva em {args.out}")
    else:
        print("Nenhum áudio recebido.")


if __name__ == "__main__":
    asyncio.run(main())

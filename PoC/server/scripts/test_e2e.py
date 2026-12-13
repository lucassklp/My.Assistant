"""
Teste ponta a ponta sem microfone: simula o Pi enviando áudio em tempo real pelo WebSocket.

    # usa o próprio TTS para gerar a fala de entrada
    uv run python scripts/test_e2e.py --say "Oi Minnie, qual é a capital da França?"
    # conversa com vários turnos (o 2º em diante sem wake word)
    uv run python scripts/test_e2e.py --say "Oi Minnie, qual é a capital da França?" \
        --say "E quantos habitantes ela tem?" --say "Não, era só isso, obrigado."
    # ou um arquivo gravado
    uv run python scripts/test_e2e.py --wav minha_fala.wav
    # música: toca por 15s e para (como o Enter/botão do cliente)
    uv run python scripts/test_e2e.py --say "Oi Minnie, toca Garota de Ipanema" --stop-music-after 15
    # música parada por voz: o 2º turno é falado com a música tocando
    uv run python scripts/test_e2e.py --say "Oi Minnie, toca Garota de Ipanema" --say "Oi Minnie, para a música"
    # volume (o script faz o papel do Pi e responde ao set_volume; começa em 50)
    uv run python scripts/test_e2e.py --say "Oi Minnie, abaixa o volume para 30"
    # idiomas: --lang é o idioma da voz sintetizada de cada turno, na ordem (o último se repete)
    uv run python scripts/test_e2e.py --lang pt --lang es --say "Olá Minnie, trocar para espanhol" \
        --say "Hola Minnie, ¿qué hora es?"

Salva cada resposta em out_e2e_<n>.wav (música em out_e2e_<n>_music.wav) e imprime a linha do tempo.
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


async def make_input(say: str | None, wav: str | None, lang: str = "pt") -> np.ndarray:
    if wav:
        audio, sr = sf.read(wav, dtype="float32", always_2d=True)
        audio = audio.mean(axis=1)
    else:
        chunks, sr = [], 24000
        async for sr, pcm in tts_client.synth_stream(say, lang):
            chunks.append(np.frombuffer(pcm, dtype=np.int16))
        audio = np.concatenate(chunks).astype(np.float32) / 32768
    if sr != SR:
        audio = soxr.resample(audio, sr, SR)
    return audio


def to_pcm(audio: np.ndarray) -> bytes:
    return (np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes()


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", default="ws://127.0.0.1:8765/ws")
    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument("--say", action="append", help="fala de um turno (repita para vários turnos)")
    g.add_argument("--wav", action="append", help="arquivo de um turno (repita para vários turnos)")
    parser.add_argument("--lang", action="append", choices=["pt", "en", "es"],
                        help="idioma da fala sintetizada de cada --say (repita; o último vale para os seguintes)")
    parser.add_argument("--out", default="out_e2e.wav", help="out_e2e.wav -> out_e2e_1.wav, out_e2e_2.wav...")
    parser.add_argument(
        "--wait-idle", type=float, default=3.0,
        help="segundos esperando o servidor ir para idle depois da última resposta (teste do timeout)",
    )
    parser.add_argument("--turn-timeout", type=float, default=45.0, help="desiste se um turno não tiver resposta")
    parser.add_argument(
        "--stop-music-after", type=float, default=10.0,
        help="segundos de música antes do próximo turno, ou do stop_music se for o último",
    )
    args = parser.parse_args()

    langs = args.lang or ["pt"]
    if args.say:
        turns = [await make_input(t, None, langs[min(i, len(langs) - 1)]) for i, t in enumerate(args.say)]
    else:
        turns = [await make_input(None, w) for w in args.wav]
    for i, t in enumerate(turns, 1):
        print(f"Turno {i}: {len(t) / SR:.2f}s de fala")
    silence_block = bytes(BLOCK * 2)
    t0 = time.perf_counter()

    def ts():
        return f"[{time.perf_counter() - t0:6.2f}s]"

    async with websockets.connect(args.server, max_size=None) as ws:
        await ws.send(json.dumps({"type": "hello", "sample_rate": SR, "channels": 1, "volume": 50}))
        st = {"open": True, "speech_end": 0.0, "volume": 50}
        pending: asyncio.Queue[tuple[bytes, int]] = asyncio.Queue()  # (pcm do turno, byte onde a fala acaba)

        async def sender():
            """Simula o mic: manda a fala do turno quando houver, senão silêncio; nada em half-duplex."""
            buf, sent, end_at = b"", 0, 0
            while True:
                if not st["open"]:
                    await asyncio.sleep(0.064)
                    continue
                if not pending.empty():  # novo turno: descarta o silêncio que sobrou do anterior
                    (buf, end_at), sent = pending.get_nowait(), 0
                if buf:
                    chunk, buf = buf[: BLOCK * 2], buf[BLOCK * 2 :]
                    sent += len(chunk)
                    if sent >= end_at > sent - len(chunk):
                        st["speech_end"] = time.perf_counter()
                else:
                    chunk = silence_block
                await ws.send(chunk)
                await asyncio.sleep(0.064)

        async def watchdog():
            while True:
                await asyncio.sleep(1)
                if turn < len(turns) and time.perf_counter() - st["turn_t0"] > args.turn_timeout:
                    print(f"{ts()} sem resposta para o turno {turn + 1} em {args.turn_timeout:.0f}s (wake word não reconhecida?)")
                    await ws.close()
                    return

        def queue_turn(audio: np.ndarray):
            st["turn_t0"] = time.perf_counter()
            # 1s de silêncio antes e 3s depois (para o VAD fechar a utterance)
            pcm = to_pcm(np.concatenate([np.zeros(SR), audio, np.zeros(SR * 3)]))
            pending.put_nowait((pcm, (SR + len(audio)) * 2))

        turn, received, out_sr, first_audio = 0, [], 24000, True
        music, music_sr, in_music = [], 48000, False
        st["music_turn_pending"] = False  # turno falado durante a música (termina em idle ou response_end)
        queue_turn(turns[0])
        send_task = asyncio.create_task(sender())
        watch_task = asyncio.create_task(watchdog())
        final_state = None
        base, ext = os.path.splitext(args.out)

        def save_music():
            nonlocal music
            if music:
                out = np.concatenate(music)
                path = f"{base}_{turn}_music{ext}"
                sf.write(path, out, music_sr)
                print(f"        {len(out) / music_sr:.2f}s de música salvos em {path}")
            music = []

        async def during_music(n_turn: int):
            await asyncio.sleep(args.stop_music_after)
            if n_turn < len(turns):
                print(f"{ts()} turno {n_turn + 1} falado com a música tocando")
                st["music_turn_pending"] = True
                queue_turn(turns[n_turn])
            else:
                print(f"{ts()} enviando stop_music (como o Enter/botão)")
                await ws.send(json.dumps({"type": "stop_music"}))

        try:
            async for msg in ws:
                if isinstance(msg, bytes):
                    if in_music:
                        music.append(np.frombuffer(msg, dtype=np.int16))
                        continue
                    if first_audio:
                        first_audio = False
                        lat = time.perf_counter() - st["speech_end"]
                        print(f"{ts()} 1º áudio da resposta ({lat:.2f}s após o fim da fala)")
                    received.append(np.frombuffer(msg, dtype=np.int16))
                    continue
                m = json.loads(msg)
                if m["type"] == "partial":
                    print(f"{ts()} parcial: {m['text']}")
                elif m["type"] == "state":
                    st["open"] = m["value"] in ("idle", "listening", "playing")
                    print(f"{ts()} estado: {m['value']}")
                    if m["value"] == "playing" and not st.get("music_started"):
                        st["music_started"] = True
                        turn += 1  # o anúncio + música contam como a resposta do turno
                        print(f"{ts()} música tocando (turno {turn}/{len(turns)})")
                        if received:
                            sf.write(f"{base}_{turn}{ext}", np.concatenate(received), out_sr)
                            print(f"        anúncio salvo em {base}_{turn}{ext}")
                        received, first_audio = [], True
                        asyncio.create_task(during_music(turn))
                    elif m["value"] == "playing" and st["music_turn_pending"]:  # ex.: volume com música
                        st["music_turn_pending"] = False
                        turn += 1
                        print(f"{ts()} fim do turno {turn}/{len(turns)} (música continua)")
                        asyncio.create_task(during_music(turn))
                    if m["value"] == "idle" and st["music_turn_pending"]:
                        st["music_turn_pending"] = False
                        turn += 1
                        print(f"{ts()} fim do turno {turn}/{len(turns)} (música parada)")
                    if turn >= len(turns) and m["value"] in ("idle", "listening"):
                        final_state = m["value"]
                        if final_state == "idle":
                            break
                elif m["type"] == "audio_start":
                    if m.get("kind") in ("music", "alarm"):
                        in_music, music_sr = True, m["sample_rate"]
                        lat = time.perf_counter() - st["speech_end"]
                        print(f"{ts()} 1º áudio da música ({lat:.2f}s após o fim da fala)")
                    else:
                        in_music, out_sr = False, m["sample_rate"]
                elif m["type"] in ("duck", "stop_audio"):
                    print(f"{ts()} {m}")
                    if m["type"] == "stop_audio":
                        save_music()
                        in_music = False
                elif m["type"] in ("transcript", "play_sound"):
                    print(f"{ts()} {m}")
                elif m["type"] == "set_volume":  # simula o mixer do Pi
                    v = m["value"] if "value" in m else st["volume"] + m.get("delta", 0)
                    st["volume"] = max(0, min(100, v))
                    print(f"{ts()} {m} -> volume {st['volume']}%")
                    await ws.send(json.dumps({"type": "volume", "ok": True, "value": st["volume"], "backend": "test"}))
                elif m["type"] == "response_end" and in_music:  # música terminou sozinha
                    print(f"{ts()} música terminou")
                    save_music()
                    in_music = False
                    await ws.send(json.dumps({"type": "playback_done"}))
                elif m["type"] == "response_end":
                    st["music_turn_pending"] = False
                    turn += 1
                    print(f"{ts()} fim da resposta {turn}/{len(turns)}")
                    if received:
                        out = np.concatenate(received)
                        path = f"{base}_{turn}{ext}"
                        sf.write(path, out, out_sr)
                        print(f"        {len(out) / out_sr:.2f}s de áudio salvos em {path}")
                    received, first_audio = [], True
                    await ws.send(json.dumps({"type": "playback_done"}))
                    if turn < len(turns):
                        queue_turn(turns[turn])
                    else:
                        # última resposta: espera o estado final (idle = conversa encerrada)
                        async def stop_later():
                            await asyncio.sleep(args.wait_idle + 1)
                            await ws.close()
                        asyncio.create_task(stop_later())
        except websockets.ConnectionClosed:
            pass
        finally:
            send_task.cancel()
            watch_task.cancel()

    if final_state == "idle":
        print("==> conversa encerrada (servidor voltou para idle)")
    elif final_state == "listening":
        print(f"==> conversa continua aberta (servidor em listening após {args.wait_idle:.0f}s)")
    else:
        print(f"==> servidor não terminou os {len(turns)} turnos")


if __name__ == "__main__":
    asyncio.run(main())

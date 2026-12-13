"""
Testa a música sem WebSocket: busca no YouTube, decodifica enquanto baixa e salva um trecho.

    uv run python scripts/test_music.py "garota de ipanema"            # 20s em out_music.wav
    uv run python scripts/test_music.py "garota de ipanema" --seconds 0  # música inteira (completa o cache)

Rode duas vezes para ver o cache: na 2ª o 1º PCM sai quase na hora.
"""
import argparse
import asyncio
import logging
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402

import config  # noqa: E402
import music  # noqa: E402


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("query")
    parser.add_argument("--seconds", type=float, default=20, help="quanto salvar (0 = tudo)")
    parser.add_argument("--out", default="out_music.wav")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")

    t0 = time.perf_counter()
    track = await asyncio.to_thread(music.search, args.query)
    if not track:
        print("nada encontrado")
        return
    print(f"[{time.perf_counter() - t0:5.2f}s] busca: {track.id} ({track.duration}s)")
    print(f"        título: {track.title}")
    print(f"        falado: {music.spoken_title(track.title)}")
    print(f"        cache:  {'sim' if music.cached(track) else 'não'}")

    sr = config.MUSIC_SAMPLE_RATE
    chunks, total, first = [], 0, True
    limit = int(args.seconds * sr * 2) if args.seconds > 0 else None
    t1 = time.perf_counter()
    gen = music.stream_pcm(track)
    try:
        async for pcm in gen:
            if first:
                first = False
                print(f"[{time.perf_counter() - t0:5.2f}s] 1º PCM ({time.perf_counter() - t1:.2f}s depois da busca)")
            chunks.append(pcm)
            total += len(pcm)
            if limit and total >= limit:
                break
    finally:
        await gen.aclose()
    audio = np.frombuffer(b"".join(chunks), dtype=np.int16)
    print(f"[{time.perf_counter() - t0:5.2f}s] {len(audio) / sr:.1f}s de áudio decodificados")
    sf.write(args.out, audio, sr)
    print(f"        salvo em {args.out}; cache agora: {'sim' if music.cached(track) else 'não'}")


if __name__ == "__main__":
    asyncio.run(main())

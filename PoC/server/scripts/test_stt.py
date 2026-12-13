"""
Testa o STT em streaming com um arquivo de áudio, simulando o microfone (chunks de 100ms).

    uv run python scripts/test_stt.py caminho/para/audio.wav [--engine nemotron|whisper] [--realtime]
"""
import argparse
import logging
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402
import soxr  # noqa: E402

import config  # noqa: E402
from stt.base import SAMPLE_RATE, load_engine  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("wav")
    parser.add_argument("--engine", default=config.STT_ENGINE)
    parser.add_argument("--chunk-ms", type=int, default=100)
    parser.add_argument("--realtime", action="store_true", help="Alimenta no ritmo real do áudio")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s [%(name)s] %(message)s")
    logging.getLogger("stt").setLevel(logging.INFO)

    audio, sr = sf.read(args.wav, dtype="float32", always_2d=True)
    audio = audio.mean(axis=1)
    if sr != SAMPLE_RATE:
        audio = soxr.resample(audio, sr, SAMPLE_RATE)
    print(f"Áudio: {len(audio) / SAMPLE_RATE:.2f}s")

    engine = load_engine(args.engine)
    # Aquecimento (primeira execução compila kernels)
    warm = engine.start()
    warm.feed(np.zeros(SAMPLE_RATE, dtype=np.float32))
    warm.finalize()

    step = SAMPLE_RATE * args.chunk_ms // 1000
    session = engine.start()
    t0 = time.perf_counter()
    for i in range(0, len(audio), step):
        partial = session.feed(audio[i : i + step])
        if partial:
            print(f"  [{(i + step) / SAMPLE_RATE:5.2f}s áudio | {time.perf_counter() - t0:5.2f}s relógio] parcial: {partial}")
        if args.realtime:
            time.sleep(args.chunk_ms / 1000)
    t_end = time.perf_counter()
    final = session.finalize()
    print(f"\nFinal ({(time.perf_counter() - t_end) * 1000:.0f}ms após fim da fala): {final}")


if __name__ == "__main__":
    main()

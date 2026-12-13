#!/usr/bin/env bash
# Sobe o serviço de TTS e o servidor principal. Ctrl+C derruba os dois.
set -euo pipefail
cd "$(dirname "$0")"
UV="${UV:-$(command -v uv || echo "$HOME/.local/bin/uv")}"
# a porta do .env vale aqui também (o config.py lê a mesma variável; o ambiente tem prioridade)
[ -z "${PORT:-}" ] && [ -f .env ] && PORT="$(sed -n 's/^PORT=\([0-9]*\).*/\1/p' .env | tail -1)"
export PORT="${PORT:-8765}"

(cd tts_service && exec "$UV" run uvicorn app:app --host 127.0.0.1 --port 8766) &
TTS_PID=$!
trap 'kill $TTS_PID 2>/dev/null' EXIT

echo "Aguardando o TTS carregar (primeira vez baixa o modelo e captura CUDA graphs)..."
until curl -sf http://127.0.0.1:8766/health >/dev/null; do
  kill -0 $TTS_PID 2>/dev/null || { echo "TTS falhou ao iniciar"; exit 1; }
  sleep 2
done

"$UV" run uvicorn main:app --host 0.0.0.0 --port "$PORT"

#!/usr/bin/env bash
# Sobe o cliente de voz (no Pi ou no PC). Configuração em .env (copie de .env.example).
# Argumentos extras vão direto para o client.py:
#   ./run.sh                    # usa o .env
#   ./run.sh --list-devices     # lista os dispositivos de áudio
#   ./run.sh --meter            # nível do microfone, sem servidor
#   ./run.sh --volume 40        # só ajusta o volume e sai
set -euo pipefail
cd "$(dirname "$0")"

if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

exec "${PYTHON:-python3}" client.py "$@"

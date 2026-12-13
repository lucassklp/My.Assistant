# PoC: Pi como cliente leve, PC como servidor de IA

O projeto principal (`src/`) roda tudo no Raspberry Pi. Nesta PoC, o Pi só **captura o microfone e toca o áudio**. O processamento pesado roda no PC (RTX 3060 12GB) da mesma rede.

```
 Raspberry Pi (client/)                         PC (server/)
┌──────────────────────┐   WebSocket :8765   ┌────────────────────────────────────────────┐
│ mic ──PCM int16──────┼────────────────────▶│ VAD (Silero) ─▶ STT streaming (Nemotron)   │
│                      │◀── parciais/estado ─┤      │ wake word no parcial ─▶ "confirm"    │
│ alto-falante ◀─PCM───┼─────────────────────┤      ▼                                     │
└──────────────────────┘                     │ LLM (Ollama/OpenRouter, frase a frase)     │
                                             │      ▼                                     │
                                             │ TTS (tts_service/, Qwen3-TTS, :8766)       │
                                             └────────────────────────────────────────────┘
```

| Etapa | Tecnologia | Observações |
|---|---|---|
| Fim de fala | Silero VAD | 600ms de silêncio encerram a frase |
| STT | NVIDIA Nemotron 3.5 ASR Streaming 0.6B (pt-BR) | Streaming real: parciais a cada 320ms e transcrição final ~100ms após o fim da fala |
| LLM | Ollama local ou OpenRouter (`LLM_PROVIDER`) | Os dois em streaming. A resposta é quebrada em frases (`.`, `!`, `?`) conforme os tokens chegam, e cada frase vai direto para o TTS |
| TTS | Qwen3-TTS 1.7B + [faster-qwen3-tts](https://pypi.org/project/faster-qwen3-tts/) (CUDA graphs) | Clona `voices/minnie_ref.wav`. Primeiro áudio em ~350ms, ~1.7x mais rápido que o tempo real |

Latência medida no PC (`scripts/test_e2e.py`), do fim da fala ao primeiro áudio da resposta: **~2s**, sendo 0,6s de VAD + ~1s de LLM + ~0,35s de TTS.

## Estrutura

```
PoC/
  client/                 # vai para o Pi
    client.py             # mic -> WebSocket -> alto-falante (half-duplex)
    confirm.wav
    requirements.txt
  server/                 # roda no PC
    main.py               # FastAPI: /ws e /health
    session.py            # máquina de estados (idle → listening → thinking → speaking)
    vad.py  intents.py  llm.py  tts_client.py  config.py
    stt/                  # nemotron.py (padrão), whisper.py (fallback)
    scripts/test_stt.py   # STT em streaming a partir de um .wav
    scripts/test_e2e.py   # simula o Pi: fala sintetizada -> servidor -> resposta em .wav
    run.sh                # sobe o TTS e o servidor
    tts_service/          # processo separado (venv próprio) para o TTS
      app.py              # POST /synthesize (streaming PCM)
      design_voice.py     # gera a voz de referência a partir de uma descrição
      voices/minnie_ref.wav / .txt
```

O TTS roda num processo separado porque a captura de CUDA graphs do faster-qwen3-tts não convive bem com outras threads usando a GPU. O `qwen-tts-hf` também exige `transformers<5.16`, enquanto o Nemotron usa a versão mais recente.

## Setup do PC (servidor)

Requisitos: GPU NVIDIA e [uv](https://docs.astral.sh/uv/) (`pip install --user uv`). O uv baixa o Python 3.12 sozinho.

```bash
cd PoC/server
uv sync                         # servidor principal
(cd tts_service && uv sync)     # serviço de TTS
cp .env.example .env            # opcional: ajustar modelo do LLM, wake words etc.
./run.sh                        # sobe TTS (:8766, só localhost) + servidor (:8765)
curl localhost:8765/health
```

Na primeira execução são baixados o Nemotron (~2.4GB), o Qwen3-TTS Base (~4GB) e o tokenizer. O TTS leva ~30s para capturar os CUDA graphs.

Liberar a porta no firewall (Fedora):

```bash
sudo firewall-cmd --add-port=8765/tcp --permanent && sudo firewall-cmd --reload
```

O IP do PC (hoje `192.168.1.229`) vem do DHCP. Vale reservá-lo no roteador para não precisar mudar o cliente.

### Voz da assistente

`tts_service/voices/minnie_ref.wav` foi gerada por descrição de voz (Qwen3-TTS VoiceDesign): "voz feminina jovem de personagem de desenho animado, bem aguda e doce, alegre...". Para gerar outras opções e escolher:

```bash
cd PoC/server/tts_service
uv run python design_voice.py --candidates 4                        # gera voices/minnie_candidate_N.wav
uv run python design_voice.py --candidates 4 --instruct "outra descrição..."
aplay voices/minnie_candidate_2.wav
cp voices/minnie_candidate_2.wav voices/minnie_ref.wav              # promove a escolhida
```

Pare o serviço de TTS antes, para liberar VRAM. Se um dia houver um clipe real da voz desejada (10 a 20s, limpo), basta colocar o áudio em `minnie_ref.wav` e a transcrição exata em `minnie_ref.txt`.

### LLM

Dois provedores, ambos em streaming:

- `LLM_PROVIDER=ollama` (padrão): local, via `/api/chat`.
- `LLM_PROVIDER=openrouter`: nuvem, via `/api/v1/chat/completions` com `stream: true` (SSE). Configure `OPENROUTER_API_KEY` e `OPENROUTER_MODEL` (um ID de https://openrouter.ai/models) no `.env`. Isso libera a VRAM do LLM no PC, mas soma a latência da internet.

No Ollama, o padrão é `OLLAMA_MODEL=qwen2.5vl:7b`, o modelo de chat que já estava instalado. Com STT e TTS ocupando ~6.7GB da GPU, esse modelo (5.9GB, com visão) **não cabe inteiro na VRAM**: parte vai para a CPU e fica lento (entre ~1 e ~8 tokens/s nos testes; a primeira chamada fria passou de 60s e caiu no texto de fallback). Para respostas rápidas, use um modelo só de texto com até ~4GB, por exemplo `ollama pull qwen3:4b` e depois `OLLAMA_MODEL=qwen3:4b` no `.env`. Também dá para usar `TTS_MODEL=Qwen/Qwen3-TTS-12Hz-0.6B-Base`, que libera ~2-3GB.

## Setup do Pi (cliente)

```bash
scp -r PoC/client pi@<ip-do-pi>:~/assistant-client
ssh pi@<ip-do-pi>
cd ~/assistant-client
sudo apt install -y libportaudio2
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python client.py --list-devices                 # descobrir o índice do ReSpeaker
.venv/bin/python client.py --server ws://192.168.1.229:8765/ws --input-device <idx> --output-device <idx>
```

Também dá para testar o cliente no próprio PC: `python client.py --server ws://localhost:8765/ws`.

Uso: diga **"Oi Minnie"**, **"Hey Minnie"** ou **"E aí Minnie"** (wake word), espere o *confirm* e faça a pergunta. Também funciona tudo numa frase só: "Oi Minnie, qual é a capital da França?". O STT costuma escrever o nome como "mini" e o "hey" como "ei", então a detecção aceita essas variantes (`WAKE_GREETINGS` × `WAKE_NAMES` no `.env`).

## Testes sem microfone

```bash
cd PoC/server
uv run python scripts/test_stt.py tts_service/voices/minnie_ref.wav --realtime   # parciais em tempo real
uv run python scripts/test_e2e.py --say "Oi Minnie, qual é a capital da França?"   # fluxo completo
```

## Protocolo WebSocket (`/ws`)

| Direção | Mensagem |
|---|---|
| cliente → servidor | `{"type":"hello","sample_rate":44100,"channels":1}` (o servidor reamostra para 16kHz) |
| cliente → servidor | binário: PCM int16 mono do microfone (só em `idle`/`listening`) |
| cliente → servidor | `{"type":"playback_done"}` quando termina de tocar a resposta |
| servidor → cliente | `{"type":"state","value":"idle｜listening｜thinking｜speaking"}` |
| servidor → cliente | `{"type":"partial","text":...}` / `{"type":"transcript","text":...}` |
| servidor → cliente | `{"type":"play_sound","name":"confirm"}` |
| servidor → cliente | `{"type":"audio_start","sample_rate":24000}`, binários PCM int16, `{"type":"audio_end"}` (uma frase) |
| servidor → cliente | `{"type":"response_end"}` |

Half-duplex: enquanto a assistente pensa ou fala, o microfone não é enviado. Isso evita que ela ouça a própria voz, já que o ReSpeaker 2-mic não tem cancelamento de eco.

## Limitações conhecidas

- O fallback `STT_ENGINE=whisper` (`uv sync --extra whisper`) foi escrito mas **não testado**.
- O cliente foi testado no PC (conexão + microfone a 44.1kHz). A reprodução no ReSpeaker do Pi ainda precisa ser validada. Se o dispositivo não aceitar 24kHz, o cliente reamostra para a taxa padrão dele.
- Sem barge-in: não dá para interromper a resposta.
- O streaming do Nemotron no transformers é marcado como experimental pela Hugging Face.

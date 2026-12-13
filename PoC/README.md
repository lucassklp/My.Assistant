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
    session.py            # máquina de estados (idle → listening → thinking → speaking / playing)
    vad.py  intents.py  llm.py  tts_client.py  config.py
    music.py              # busca no YouTube (yt-dlp), toca enquanto baixa (ffmpeg), cache
    stt/                  # nemotron.py (padrão), whisper.py (fallback)
    scripts/test_stt.py   # STT em streaming a partir de um .wav
    scripts/test_e2e.py   # simula o Pi: fala sintetizada -> servidor -> resposta em .wav
    scripts/test_music.py # busca + download/decodificação de uma música, sem WebSocket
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
sudo apt install -y python3-lgpio python3-rpi.gpio   # backend do botão (GPIO17) do ReSpeaker
python3 -m venv --system-site-packages .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python client.py --list-devices                 # descobrir o índice do ReSpeaker
.venv/bin/python client.py --server ws://192.168.1.229:8765/ws --input-device <idx> --output-device <idx>
```

Também dá para testar o cliente no próprio PC: `python client.py --server ws://localhost:8765/ws`.

Uso: diga **"Oi Minnie"**, **"Hey Minnie"** ou **"E aí Minnie"** (wake word), espere o *confirm* e faça a pergunta. Também funciona tudo numa frase só: "Oi Minnie, qual é a capital da França?". O STT costuma escrever o nome como "mini" e o "hey" como "ei", então a detecção aceita essas variantes (`WAKE_GREETINGS` × `WAKE_NAMES` no `.env`).

### Modo conversa

Depois da wake word, a Minnie **continua ouvindo**. As perguntas seguintes não precisam de "Oi Minnie" e usam o contexto da conversa ("E quantos habitantes ela tem?"). Quando um assunto parece resolvido, ela pergunta se pode ajudar em mais alguma coisa. A conversa termina:

- **Com uma despedida:** quando você diz que não precisa de mais nada ("não, era só isso", "tchau, Minnie"). A própria LLM classifica isso e escreve um marcador (`[FIM]`) no fim da resposta. O servidor tira o marcador antes do TTS, ela se despede e volta para `idle`.
- **Por silêncio:** se ninguém falar por `CONVERSATION_SILENCE_TIMEOUT_S` (10s) depois que ela termina de falar.

Cada conversa nova começa sem histórico. Para o cliente, o modo conversa é só o estado `listening`, então nada muda no Pi. As configurações ficam no `.env`: `CONVERSATION_SILENCE_TIMEOUT_S`, `CONVERSATION_MAX_MESSAGES` e `CONVERSATION_END_MARKER`. As regras do prompt estão em `CONVERSATION_PROMPT`, no `config.py`.

### Música

"Oi Minnie, **toca** Garota de Ipanema" (ou "coloca", "bota", "põe", "quero ouvir", "toca a música..."). A Minnie busca no YouTube, pega o melhor resultado (sem lives e com até `MUSIC_MAX_DURATION_S`), diz "Vou tocar *<título>* para você" e toca. "Toca" sozinho faz ela perguntar qual música.

- **Toca enquanto baixa:** depois da busca (~1s), o anúncio e o download começam juntos. O yt-dlp manda o áudio pelo stdout, e o servidor grava em `cache/music/<id>.audio` e passa para o ffmpeg ao mesmo tempo. O PCM (48kHz mono) vai pelo mesmo WebSocket da voz, então o Pi não precisa de nada novo. Na primeira vez a música começa ~8s depois do pedido: o download leva menos de 1s, o resto é o yt-dlp extraindo o vídeo e a espera que o YouTube impõe quando o vídeo tem anúncio. **Do cache**, a música começa logo depois do anúncio.
- **Cache:** por ID do vídeo, até `MUSIC_CACHE_MAX_MB` (apaga as tocadas há mais tempo).
- **Parar:** "Oi Minnie" abaixa a música (`MUSIC_DUCK_GAIN`) e espera um comando. "Para", "pare", "chega", "desliga" ou "para a música" param a música. Qualquer outro pedido também para a música e é respondido. Se ninguém falar nada, o volume volta. Também param a música: **Enter** no terminal do cliente e o **botão do ReSpeaker** (GPIO17, `--button-gpio`, `-1` desliga).
- Durante a música o mic fica aberto, mas só a wake word é procurada. O ReSpeaker não tem cancelamento de eco, então com a música muito alta perto do mic a wake word pode falhar: nesse caso, use o botão.
- Requisitos no PC: `ffmpeg` e `node` (o YouTube exige um runtime JS no yt-dlp, `MUSIC_JS_RUNTIME`). O `yt-dlp` vem pelo `uv sync`. Se o YouTube mudar e a música parar de funcionar, rode `uv lock --upgrade-package yt-dlp && uv sync`.

### Volume

"Oi Minnie, **abaixa o volume para 30**" (0 a 100). O número pode vir em dígitos ou por extenso ("setenta e cinco"), com ou sem "por cento". "Para 30" é sempre o valor final, não "30 a menos". Ela confirma falando o número por extenso ("Pronto, volume em trinta."), porque o TTS lê mal os dígitos.

| Pedido | Exemplos | Resultado |
|---|---|---|
| Valor | "abaixa/abaixe/abaixar o volume para 30", "diminua o volume pra 20%", "aumente o volume para setenta e cinco", "coloca o volume em 50", "volume 40", "abaixa para trinta" | o valor dito |
| Abaixar um passo | "abaixa o volume", "abaixe/diminua/diminui/reduz o volume", "diminui um pouco o volume", "abaixa o som", "abaixa a música", "abaixa um pouco", "fala mais baixo", "o volume tá muito alto" | −`VOLUME_STEP` (10) |
| Aumentar um passo | "aumenta o volume", "aumente/sobe/suba/levanta o volume", "suba um pouquinho o volume", "aumenta o som", "aumenta", "fala mais alto", "mais alto", "o volume tá muito baixo" | +`VOLUME_STEP` (10) |
| Máximo | "volume máximo", "volume no máximo", "coloca o volume no máximo", "som no máximo", "aumenta tudo", "aumenta ao máximo", "volume no talo" | 100 |
| Mínimo | "volume mínimo", "volume no mínimo" | `VOLUME_MIN_LEVEL` (10, ainda audível) |
| Mudo | "fique muda", "fica muda", "fica em silêncio", "silencia", "muta", "modo silencioso", "coloca no mudo", "tira o som", "zera o volume", "volume zero" | 0 (ela avisa antes de ficar muda) |
| Voltar do mudo | "volta o som", "tira do mudo", "desmuta", "volta a falar", "liga o som" | o último volume antes do mudo (ou `VOLUME_UNMUTE_DEFAULT`, 50) |
| Perguntar | "qual é o volume?", "em quanto está o volume?" | "O volume está em trinta." |
| Sem valor | "muda o volume", "volume" | ela pergunta para quanto |

- Os verbos valem no imperativo, no infinitivo e na 3ª pessoa: abaixa/abaixe/abaixar, baixa/baixe/baixar, diminui/diminua/diminuir, reduz/reduza/reduzir, aumenta/aumente/aumentar, sobe/suba/subir, levanta/levante/levantar, eleva/eleve/elevar. Para definir um valor: coloca, bota, põe, deixa, muda, ajusta, define, regula, altera, configura, troca, "quero o volume em 30".
- Pode começar com "você pode", "pode", "por favor", "consegue", "dá pra", "quero que" e terminar com "por favor".
- "Som", "música" e "áudio" só contam como volume com abaixar/aumentar ou com um valor. "Bota o som do Djavan" continua sendo música, e "fica quieta" vai para a LLM.
- Com o volume em 0, a Minnie continua ouvindo: "Oi Minnie, volta o som" (o *confirm* não toca, porque está mudo).
- Quem muda o volume é o **cliente**, no mixer ALSA do Pi (`amixer -M sset <controle> N%`, escala perceptiva como a do `alsamixer`). Depois a Minnie confirma em voz alta, já no volume novo: "Pronto, volume em 30."
- A placa é a do `--output-device` (o `(hw:N,M)` no nome do dispositivo), não a placa padrão do ALSA: no Pi a padrão costuma ser o fone do próprio Pi ou o PipeWire, e mexer nela não muda o som que sai no ReSpeaker. Com a saída `default` (sem `--output-device`), o `asound.conf` do ReSpeaker manda o som para ele, mas o mixer padrão continua no fone do Pi (placa 0): nesse caso o cliente usa a placa do ReSpeaker que achar em `/proc/asound/cards`. O controle é o 1º que existir entre `Master`, `PCM`, `Playback`, `Speaker`, `Headphone`, `Digital`. No ReSpeaker (wm8960) é o `Playback`, o volume digital, que vale para o alto-falante e para o P2. Para escolher outro: `--mixer-card` / `--mixer-control` (ou `ASSISTANT_MIXER_CARD` / `ASSISTANT_MIXER_CONTROL`). Ex.: `--mixer-control Speaker`. Diagnóstico: `python client.py --output-device <idx> --mixer-info` mostra a saída, o controle escolhido (`*`) e o volume de cada controle da placa; `--volume 40` ajusta e mostra o resultado.
- Sem `amixer` (ou com `--mixer-control soft`), o volume vira um ganho por software no áudio tocado.
- **Com música tocando:** "Oi Minnie, abaixa o volume para 20" (ou "abaixa a música", "fica muda"...) muda o volume e a música continua, sem resposta falada, que se misturaria à música. "Qual é o volume?" é ignorado nesse caso.

## Testes sem microfone

```bash
cd PoC/server
uv run python scripts/test_stt.py tts_service/voices/minnie_ref.wav --realtime   # parciais em tempo real
uv run python scripts/test_e2e.py --say "Oi Minnie, qual é a capital da França?"   # fluxo completo
uv run python scripts/test_e2e.py --say "Oi Minnie, qual é a capital da França?" \
    --say "E quantos habitantes ela tem?" --say "Não, era só isso, obrigado."           # conversa
uv run python scripts/test_music.py "garota de ipanema"                            # busca + 20s em out_music.wav
uv run python scripts/test_e2e.py --say "Oi Minnie, toca Garota de Ipanema" --stop-music-after 15
uv run python scripts/test_e2e.py --say "Oi Minnie, toca Garota de Ipanema" --say "Oi Minnie, para a música"
uv run python scripts/test_e2e.py --say "Oi Minnie, abaixa o volume para 30"                 # volume (Pi simulado)
```

## Protocolo WebSocket (`/ws`)

| Direção | Mensagem |
|---|---|
| cliente → servidor | `{"type":"hello","sample_rate":44100,"channels":1,"volume":70}` (o servidor reamostra para 16kHz) |
| cliente → servidor | binário: PCM int16 mono do microfone (só em `idle`/`listening`/`playing`) |
| cliente → servidor | `{"type":"playback_done"}` quando termina de tocar a resposta |
| cliente → servidor | `{"type":"stop_music"}` (Enter / botão) |
| cliente → servidor | `{"type":"volume","ok":true,"value":30,"backend":"amixer 'Master'"}` (resposta ao `set_volume`; com erro: `"ok":false,"error":...`) |
| servidor → cliente | `{"type":"state","value":"idle｜listening｜thinking｜speaking｜playing"}` |
| servidor → cliente | `{"type":"partial","text":...}` / `{"type":"transcript","text":...}` |
| servidor → cliente | `{"type":"play_sound","name":"confirm"}` |
| servidor → cliente | `{"type":"audio_start","sample_rate":24000}`, binários PCM int16, `{"type":"audio_end"}` (uma frase) |
| servidor → cliente | música: `{"type":"audio_start","sample_rate":48000,"kind":"music"}` + binários (em tempo real, ~1s adiantado) |
| servidor → cliente | `{"type":"duck","value":0.2}` / `1.0` (volume da música) e `{"type":"stop_audio"}` (descarta o que falta tocar) |
| servidor → cliente | `{"type":"set_volume","value":30}` ou `{"type":"set_volume","delta":-10}` (volume de saída do Pi, 0-100) |
| servidor → cliente | `{"type":"response_end"}` |

Half-duplex: enquanto a assistente pensa ou fala, o microfone não é enviado. Isso evita que ela ouça a própria voz, já que o ReSpeaker 2-mic não tem cancelamento de eco.

## Limitações conhecidas

- O fallback `STT_ENGINE=whisper` (`uv sync --extra whisper`) foi escrito mas **não testado**.
- O cliente foi testado no PC (conexão + microfone a 44.1kHz). A reprodução no ReSpeaker do Pi ainda precisa ser validada. Se o dispositivo não aceitar 24kHz, o cliente reamostra para a taxa padrão dele.
- Sem barge-in: não dá para interromper a resposta.
- O streaming do Nemotron no transformers é marcado como experimental pela Hugging Face.

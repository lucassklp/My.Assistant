"""Configuração do servidor principal, lida de variáveis de ambiente / .env."""
import os

from dotenv import load_dotenv

HERE = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(HERE, ".env"))


def _list(name: str, default: str) -> list[str]:
    return [w.strip() for w in os.getenv(name, default).split(",") if w.strip()]


HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8765"))

# Idioma (pt | en | es): o inicial; depois vale o último escolhido ("Oi Minnie, troca para espanhol" ou o
# seletor do PWA), salvo em SETTINGS_FILE. Os textos e prompts de cada idioma ficam em i18n.py.
DEFAULT_LANGUAGE = os.getenv("DEFAULT_LANGUAGE", "pt")
SETTINGS_FILE = os.getenv("SETTINGS_FILE", os.path.join(HERE, "data", "settings.json"))

# STT
STT_ENGINE = os.getenv("STT_ENGINE", "nemotron")  # nemotron | whisper
STT_DEVICE = os.getenv("STT_DEVICE", "cuda")
NEMOTRON_MODEL = os.getenv("NEMOTRON_MODEL", "nvidia/nemotron-3.5-asr-streaming-0.6b")
# o locale de cada idioma (STT_LOCALE_PT/EN/ES) está em i18n.py
# Contexto à direita (lookahead) em frames de 80ms: 0=80ms, 3=320ms, 6=560ms, 13=1120ms.
# Menor = parciais mais rápidos; maior = um pouco mais preciso.
NEMOTRON_LOOKAHEAD = int(os.getenv("NEMOTRON_LOOKAHEAD", "3"))
NEMOTRON_DTYPE = os.getenv("NEMOTRON_DTYPE", "bfloat16")  # bfloat16 | float16 | float32
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "large-v3-turbo")
WHISPER_COMPUTE_TYPE = os.getenv("WHISPER_COMPUTE_TYPE", "float16")
WHISPER_PARTIAL_INTERVAL_S = float(os.getenv("WHISPER_PARTIAL_INTERVAL_S", "0.5"))

# VAD / endpointing
VAD_THRESHOLD = float(os.getenv("VAD_THRESHOLD", "0.5"))
VAD_MIN_SILENCE_MS = int(os.getenv("VAD_MIN_SILENCE_MS", "600"))
VAD_SPEECH_PAD_MS = int(os.getenv("VAD_SPEECH_PAD_MS", "200"))

# Diálogo
# Wake word = cumprimento + nome ("oi minnie", "hey minnie", "e aí minnie").
# O STT costuma escrever "Minnie" como "mini" e "hey" como "ei", por isso as variantes.
WAKE_GREETINGS = _list("WAKE_GREETINGS", "oi,hey,hei,ei,e ai,eai,ai")
WAKE_NAMES = _list("WAKE_NAMES", "minnie,mini,minie,minni,miny,mine")
LISTEN_TIMEOUT_S = float(os.getenv("LISTEN_TIMEOUT_S", "8"))

# Modo conversa: depois de acordar, continua ouvindo sem wake word até a LLM marcar o fim
# (despedida / "não, era só isso") com CONVERSATION_END_MARKER, ou até o silêncio abaixo.
CONVERSATION_END_MARKER = os.getenv("CONVERSATION_END_MARKER", "[FIM]")
CONVERSATION_SILENCE_TIMEOUT_S = float(os.getenv("CONVERSATION_SILENCE_TIMEOUT_S", "10"))  # 0 = sem limite
CONVERSATION_MAX_MESSAGES = int(os.getenv("CONVERSATION_MAX_MESSAGES", "30"))

# LLM
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "ollama")  # ollama | openrouter
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5vl:7b")
OPENROUTER_URL = os.getenv("OPENROUTER_URL", "https://openrouter.ai/api/v1")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "")  # ex.: veja https://openrouter.ai/models
# Esforço de raciocínio (modelos com reasoning): minimal | low | medium | high | vazio = padrão do modelo.
# "minimal" derruba o tempo até o 1º token (gemini flash: ~4s -> ~1.3s).
OPENROUTER_REASONING_EFFORT = os.getenv("OPENROUTER_REASONING_EFFORT", "minimal")
# SYSTEM_PROMPT, CONVERSATION_PROMPT, DATETIME_PROMPT, DATETIME_EXTRACT_PROMPT e LLM_FALLBACK_TEXT de cada
# idioma estão em i18n.py (o .env ainda pode trocá-los: SYSTEM_PROMPT_EN=..., SYSTEM_PROMPT=... = português).

# TTS (microserviço separado em tts_service/)
TTS_URL = os.getenv("TTS_URL", "http://127.0.0.1:8766")
# Depois da 1ª frase, junta as frases já prontas do LLM até este tamanho por chamada de TTS.
TTS_GROUP_MAX_CHARS = int(os.getenv("TTS_GROUP_MAX_CHARS", "300"))

# Música (YouTube via yt-dlp + ffmpeg): "Oi Minnie, toca <música>"
MUSIC_CACHE_DIR = os.getenv("MUSIC_CACHE_DIR", os.path.join(HERE, "cache", "music"))
MUSIC_CACHE_MAX_MB = int(os.getenv("MUSIC_CACHE_MAX_MB", "2000"))  # 0 = sem limite
MUSIC_SAMPLE_RATE = int(os.getenv("MUSIC_SAMPLE_RATE", "48000"))
MUSIC_VOLUME = float(os.getenv("MUSIC_VOLUME", "0.7"))  # ganho aplicado no ffmpeg
MUSIC_DUCK_GAIN = float(os.getenv("MUSIC_DUCK_GAIN", "0.2"))  # volume enquanto ouve um comando
MUSIC_SEARCH_RESULTS = int(os.getenv("MUSIC_SEARCH_RESULTS", "5"))
MUSIC_MAX_DURATION_S = float(os.getenv("MUSIC_MAX_DURATION_S", "900"))  # ignora vídeos mais longos
MUSIC_LEAD_S = float(os.getenv("MUSIC_LEAD_S", "1.0"))  # quanto o servidor manda adiantado ao cliente
MUSIC_WAKE_MAX_UTT_S = float(os.getenv("MUSIC_WAKE_MAX_UTT_S", "6"))  # com música, corta utterances longas
MUSIC_JS_RUNTIME = os.getenv("MUSIC_JS_RUNTIME", "node")  # o YouTube exige um runtime JS (node | deno)
# as frases faladas (MUSIC_*_TEXT, VOLUME_*_TEXT, ALARM_*_TEXT) estão em i18n.py, uma por idioma

# Volume de saída do Pi: "Oi Minnie, abaixa o volume para 30" (0-100). Quem aplica é o cliente (amixer).
VOLUME_STEP = int(os.getenv("VOLUME_STEP", "10"))  # "aumenta o volume" sem número
VOLUME_MIN_LEVEL = int(os.getenv("VOLUME_MIN_LEVEL", "10"))  # "volume no mínimo" (o mudo é "fica muda")
VOLUME_UNMUTE_DEFAULT = int(os.getenv("VOLUME_UNMUTE_DEFAULT", "50"))  # "volta o som" sem volume anterior

# Horas e agendamentos: "que horas são?", "alarme em 10 minutos", "agende dentista na próxima quarta às 10h"
TIMEZONE = os.getenv("TIMEZONE", "Europe/Lisbon")  # nome IANA (ex.: America/Sao_Paulo)
ALARMS_FILE = os.getenv("ALARMS_FILE", os.path.join(HERE, "data", "alarms.json"))
ALARM_DURATION_S = float(os.getenv("ALARM_DURATION_S", "10"))  # duração da musiquinha
ALARM_VOLUME = float(os.getenv("ALARM_VOLUME", "0.5"))  # ganho da musiquinha (0-1)
ALARM_DEFAULT_TIME = os.getenv("ALARM_DEFAULT_TIME", "09:00")  # "agende X amanhã" sem hora
ALARM_MISSED_GRACE_S = float(os.getenv("ALARM_MISSED_GRACE_S", "600"))  # sem cliente: toca se atrasar até isso

# PWA (web/): servido em http://PC:PORT/ e, com TLS, em https://PC:HTTPS_PORT/ (mic, service worker e push
# exigem HTTPS fora do localhost). O certificado vem de uma CA local gerada em CERTS_DIR (instale ca.crt no celular).
WEB_DIR = os.path.join(HERE, "web")
HTTPS_PORT = int(os.getenv("HTTPS_PORT", "8443"))  # 0 = sem HTTPS
HTTPS_HOSTS = _list("HTTPS_HOSTS", "")  # nomes/IPs extras no certificado (além de localhost, hostname e IP da LAN)
CERTS_DIR = os.getenv("CERTS_DIR", os.path.join(HERE, "data", "certs"))

# Push notification dos alarmes (Web Push / VAPID)
PUSH_SUBJECT = os.getenv("PUSH_SUBJECT", "mailto:minnie@example.com")  # contato exigido pelos serviços de push
PUSH_FILE = os.getenv("PUSH_FILE", os.path.join(HERE, "data", "push_subscriptions.json"))
VAPID_KEY_FILE = os.getenv("VAPID_KEY_FILE", os.path.join(HERE, "data", "vapid_private.pem"))

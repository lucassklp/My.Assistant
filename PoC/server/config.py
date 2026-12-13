"""Configuração do servidor principal, lida de variáveis de ambiente / .env."""
import os

from dotenv import load_dotenv

HERE = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(HERE, ".env"))


def _list(name: str, default: str) -> list[str]:
    return [w.strip() for w in os.getenv(name, default).split(",") if w.strip()]


HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8765"))

# STT
STT_ENGINE = os.getenv("STT_ENGINE", "nemotron")  # nemotron | whisper
STT_DEVICE = os.getenv("STT_DEVICE", "cuda")
NEMOTRON_MODEL = os.getenv("NEMOTRON_MODEL", "nvidia/nemotron-3.5-asr-streaming-0.6b")
NEMOTRON_LANGUAGE = os.getenv("NEMOTRON_LANGUAGE", "pt-BR")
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
SYSTEM_PROMPT = os.getenv(
    "SYSTEM_PROMPT",
    "Você é a Minnie, uma assistente de voz simpática, alegre e carinhosa que fala português do Brasil. "
    "As pessoas te chamam dizendo \"Oi Minnie\", \"Hey Minnie\" ou \"E aí Minnie\"; "
    "se perguntarem seu nome, diga que é Minnie. "
    "Suas respostas serão lidas em voz alta: retorne apenas texto corrido e limpo, sem formatação, "
    "sem markdown, sem listas, sem emojis e sem tags. Seja breve: no máximo 3 ou 4 frases curtas, "
    "a menos que peçam mais detalhes.",
)
LLM_FALLBACK_TEXT = os.getenv(
    "LLM_FALLBACK_TEXT", "Desculpe, não consegui acessar o modelo de linguagem agora."
)

# TTS (microserviço separado em tts_service/)
TTS_URL = os.getenv("TTS_URL", "http://127.0.0.1:8766")
# Depois da 1ª frase, junta as frases já prontas do LLM até este tamanho por chamada de TTS.
TTS_GROUP_MAX_CHARS = int(os.getenv("TTS_GROUP_MAX_CHARS", "300"))

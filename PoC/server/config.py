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
SYSTEM_PROMPT = os.getenv(
    "SYSTEM_PROMPT",
    "Você é a Minnie, uma assistente de voz simpática, alegre e carinhosa que fala português do Brasil. "
    "As pessoas te chamam dizendo \"Oi Minnie\", \"Hey Minnie\" ou \"E aí Minnie\"; "
    "se perguntarem seu nome, diga que é Minnie. "
    "Suas respostas serão lidas em voz alta: retorne apenas texto corrido e limpo, sem formatação, "
    "sem markdown, sem listas, sem emojis e sem tags. Seja breve: no máximo 3 ou 4 frases curtas, "
    "a menos que peçam mais detalhes.",
)
# Regras do modo conversa, sempre anexadas ao SYSTEM_PROMPT (mesmo se ele vier do .env).
CONVERSATION_PROMPT = os.getenv(
    "CONVERSATION_PROMPT",
    "Isto é uma conversa por voz que continua até a pessoa encerrar. "
    "Quando sua resposta resolver o assunto (uma pergunta respondida, um pedido atendido), termine com uma "
    "pergunta curta e variada para saber se ela precisa de mais algo, como \"Posso ajudar em mais alguma coisa?\" "
    "ou \"Quer saber mais alguma coisa?\". Não faça essa pergunta quando a pessoa estiver no meio de um assunto, "
    "pedindo continuação ou detalhes. "
    "Quando a pessoa disser que não precisa de mais nada (\"não, era só isso\", \"não, obrigado\", \"tá ótimo\") "
    "ou se despedir (\"tchau\", \"valeu, Minnie\", \"boa noite\"), responda só com uma despedida curtíssima e "
    "escreva {marker} no final. Se ela responder com um novo pedido, continue normalmente. "
    "Um \"obrigado\" no meio de um assunto, seguido de outro pedido, não encerra a conversa. "
    "Nunca escreva {marker} em nenhuma outra situação.",
).replace("{marker}", CONVERSATION_END_MARKER)
# Data/hora atuais, anexadas ao prompt ({now} = "domingo, 13 de dezembro de 2026, 15:20 (fuso Europe/Lisbon)")
DATETIME_PROMPT = os.getenv(
    "DATETIME_PROMPT",
    "Agora é {now}. Use isso para perguntas sobre datas e dias da semana; diga horas e datas por extenso.",
)
# Agendamentos que o parser local não entendeu ("agende dentista no fim de semana que vem de tarde")
DATETIME_EXTRACT_PROMPT = os.getenv(
    "DATETIME_EXTRACT_PROMPT",
    "Agora é {now}. A mensagem do usuário é um pedido de alarme, lembrete ou agendamento, transcrito de voz. "
    "Responda apenas com um JSON, sem nenhum outro texto: "
    "{\"datetime\": \"AAAA-MM-DDTHH:MM:SS\" (horário local, no futuro) ou null se o pedido não disser quando, "
    "\"label\": o compromisso em poucas palavras, com acentos, ou \"\" se for só um alarme}. "
    "Regras: sem hora, use 09:00; de manhã = 09:00, à tarde = 15:00, à noite = 20:00; "
    "fim de semana = sábado; durações (\"em 10 minutos\") contam a partir de agora.",
)
LLM_FALLBACK_TEXT = os.getenv(
    "LLM_FALLBACK_TEXT", "Desculpe, não consegui acessar o modelo de linguagem agora."
)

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
MUSIC_ANNOUNCE_TEXT = os.getenv("MUSIC_ANNOUNCE_TEXT", "Vou tocar {title} para você.")
MUSIC_NOT_FOUND_TEXT = os.getenv("MUSIC_NOT_FOUND_TEXT", "Não encontrei essa música no YouTube.")
MUSIC_ERROR_TEXT = os.getenv("MUSIC_ERROR_TEXT", "Desculpe, não consegui tocar essa música.")
MUSIC_ASK_TEXT = os.getenv("MUSIC_ASK_TEXT", "Qual música você quer ouvir?")

# Volume de saída do Pi: "Oi Minnie, abaixa o volume para 30" (0-100). Quem aplica é o cliente (amixer).
VOLUME_STEP = int(os.getenv("VOLUME_STEP", "10"))  # "aumenta o volume" sem número
VOLUME_MIN_LEVEL = int(os.getenv("VOLUME_MIN_LEVEL", "10"))  # "volume no mínimo" (o mudo é "fica muda")
VOLUME_UNMUTE_DEFAULT = int(os.getenv("VOLUME_UNMUTE_DEFAULT", "50"))  # "volta o som" sem volume anterior
# {value} é o número por extenso ("trinta"): o TTS lê mal os dígitos
VOLUME_DONE_TEXT = os.getenv("VOLUME_DONE_TEXT", "Pronto, volume em {value}.")
VOLUME_MAX_TEXT = os.getenv("VOLUME_MAX_TEXT", "Pronto, volume no máximo.")
VOLUME_QUERY_TEXT = os.getenv("VOLUME_QUERY_TEXT", "O volume está em {value}.")
VOLUME_MUTE_TEXT = os.getenv(  # falado antes de zerar o volume
    "VOLUME_MUTE_TEXT", "Tudo bem, vou ficar quietinha. Para voltar, diga: Oi Minnie, volta o som."
)
VOLUME_ASK_TEXT = os.getenv("VOLUME_ASK_TEXT", "Para quanto? Diga, por exemplo: volume em cinquenta.")
VOLUME_ERROR_TEXT = os.getenv("VOLUME_ERROR_TEXT", "Desculpe, não consegui mudar o volume.")

# Horas e agendamentos: "que horas são?", "alarme em 10 minutos", "agende dentista na próxima quarta às 10h"
TIMEZONE = os.getenv("TIMEZONE", "Europe/Lisbon")  # nome IANA (ex.: America/Sao_Paulo)
ALARMS_FILE = os.getenv("ALARMS_FILE", os.path.join(HERE, "data", "alarms.json"))
ALARM_DURATION_S = float(os.getenv("ALARM_DURATION_S", "10"))  # duração da musiquinha
ALARM_VOLUME = float(os.getenv("ALARM_VOLUME", "0.5"))  # ganho da musiquinha (0-1)
ALARM_DEFAULT_TIME = os.getenv("ALARM_DEFAULT_TIME", "09:00")  # "agende X amanhã" sem hora
ALARM_MISSED_GRACE_S = float(os.getenv("ALARM_MISSED_GRACE_S", "600"))  # sem cliente: toca se atrasar até isso
# {when} = "hoje às dez e trinta", {duration} = "dez minutos", {label} = o compromisso
ALARM_SET_TEXT = os.getenv("ALARM_SET_TEXT", "Pronto, alarme para {when}.")
ALARM_SET_RELATIVE_TEXT = os.getenv("ALARM_SET_RELATIVE_TEXT", "Pronto, alarme para daqui a {duration}.")
ALARM_SCHEDULED_TEXT = os.getenv("ALARM_SCHEDULED_TEXT", "Pronto, agendei {label} para {when}.")
ALARM_ASK_TEXT = os.getenv("ALARM_ASK_TEXT", "Para quando?")
ALARM_PAST_TEXT = os.getenv("ALARM_PAST_TEXT", "Esse horário já passou.")
ALARM_NONE_TEXT = os.getenv("ALARM_NONE_TEXT", "Você não tem nenhum alarme.")
ALARM_CANCELED_TEXT = os.getenv("ALARM_CANCELED_TEXT", "Pronto, cancelei {what}.")

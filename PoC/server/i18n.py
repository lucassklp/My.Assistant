"""
Idiomas da assistente: português (pt), inglês (en) e espanhol (es).

O idioma é global (do servidor, não da conexão): "Oi Minnie, troca para espanhol" no Pi também muda o
PWA, e o seletor do PWA muda o Pi. Fica salvo em SETTINGS_FILE e sobrevive a reinícios.

Ele decide o STT (locale do Nemotron / código do Whisper), a voz (idioma do Qwen3-TTS), o prompt da LLM,
as respostas fixas (tabela TEXTS) e os parsers de comandos (intents.py / timeparse.py para o português,
lang_en.py e lang_es.py para os outros).

Os textos podem ser trocados pelo .env: KEY_EN / KEY_ES / KEY_PT (ex.: VOLUME_DONE_TEXT_ES=...).
Sem sufixo (VOLUME_DONE_TEXT=...) vale só para o português, como antes do multi-idioma.
"""
import importlib
import json
import logging
import os
from dataclasses import dataclass
from typing import Callable

import config

log = logging.getLogger("i18n")


@dataclass(frozen=True)
class Language:
    code: str  # "pt" | "en" | "es"
    name: str  # nome no próprio idioma (seletor do PWA)
    locale: str  # BCP 47, para o PWA formatar datas
    stt: str  # locale do Nemotron ("pt-BR", "en-US", "es-ES" ou "auto")
    whisper: str  # código do Whisper
    tts: str  # idioma do Qwen3-TTS (o serviço de TTS recebe o código e traduz)


LANGUAGES: dict[str, Language] = {
    "pt": Language("pt", "Português", "pt-BR", os.getenv("STT_LOCALE_PT", os.getenv("NEMOTRON_LANGUAGE", "pt-BR")),
                   "pt", "Portuguese"),
    "en": Language("en", "English", "en-US", os.getenv("STT_LOCALE_EN", "en-US"), "en", "English"),
    "es": Language("es", "Español", "es-ES", os.getenv("STT_LOCALE_ES", "es-ES"), "es", "Spanish"),
}

# Cumprimentos da wake word de todos os idiomas, sempre aceitos (somados a WAKE_GREETINGS): logo depois de
# trocar para o espanhol a pessoa ainda pode dizer "Oi Minnie", e o STT em espanhol escreve "Hola Minnie".
WAKE_GREETINGS = {
    "pt": ["oi", "ola", "ei", "e ai", "eai"],
    "en": ["hey", "hi", "hello", "hei", "ok"],
    "es": ["hola", "oye", "ey"],
}


# --- idioma atual ---------------------------------------------------------------------------
class _State:
    def __init__(self, path: str, default: str):
        self.path = path
        self.code = default if default in LANGUAGES else "pt"
        self.listeners: list[Callable[[str], None]] = []  # chamados com o novo código quando ele muda
        try:
            with open(path, encoding="utf-8") as f:
                saved = json.load(f).get("language")
            if saved in LANGUAGES:
                self.code = saved
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError) as exc:
            log.error("não consegui ler %s (%s): usando %s", path, exc, self.code)

    def _save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        data["language"] = self.code
        tmp = f"{self.path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)


_state = _State(config.SETTINGS_FILE, config.DEFAULT_LANGUAGE)


def current() -> str:
    return _state.code


def get(code: str | None = None) -> Language:
    return LANGUAGES[code or _state.code]


def set_language(code: str) -> bool:
    """Troca o idioma de todos os clientes. Devolve False se já era esse."""
    if code not in LANGUAGES:
        raise ValueError(f"idioma desconhecido: {code}")
    if code == _state.code:
        return False
    log.info("idioma: %s -> %s", _state.code, code)
    _state.code = code
    _state._save()
    for listener in list(_state.listeners):
        try:
            listener(code)
        except Exception:  # noqa: BLE001
            log.exception("erro num listener do idioma")
    return True


def add_listener(fn: Callable[[str], None]):
    _state.listeners.append(fn)


def remove_listener(fn: Callable[[str], None]):
    if fn in _state.listeners:
        _state.listeners.remove(fn)


def module(code: str):
    """Parsers e frases do idioma (lang_en / lang_es); None para o português (intents.py e timeparse.py)."""
    return None if code == "pt" else importlib.import_module(f"lang_{code}")


# --- textos ---------------------------------------------------------------------------------
def t(key: str, lang: str | None = None, **values) -> str:
    """
    Texto fixo no idioma (o atual se lang=None), com {nome} trocado pelos valores.
    Ordem: .env KEY_XX > .env KEY (só português) > TEXTS[lang] > TEXTS["pt"].
    """
    lang = lang or _state.code
    text = os.getenv(f"{key}_{lang.upper()}")
    if text is None and lang == "pt":
        text = os.getenv(key)
    if text is None:
        text = TEXTS[lang].get(key, TEXTS["pt"][key])
    for name, value in values.items():  # replace, não format: os prompts têm chaves de JSON
        text = text.replace("{" + name + "}", str(value))
    return text


TEXTS: dict[str, dict[str, str]] = {
    "pt": {
        # LLM
        "SYSTEM_PROMPT": (
            "Você é a Minnie, uma assistente de voz simpática, alegre e carinhosa que fala português do Brasil. "
            "As pessoas te chamam dizendo \"Oi Minnie\", \"Hey Minnie\" ou \"E aí Minnie\"; "
            "se perguntarem seu nome, diga que é Minnie. "
            "Suas respostas serão lidas em voz alta: retorne apenas texto corrido e limpo, sem formatação, "
            "sem markdown, sem listas, sem emojis e sem tags. Seja breve: no máximo 3 ou 4 frases curtas, "
            "a menos que peçam mais detalhes."
        ),
        "CONVERSATION_PROMPT": (
            "Isto é uma conversa por voz que continua até a pessoa encerrar. "
            "Quando sua resposta resolver o assunto (uma pergunta respondida, um pedido atendido), termine com uma "
            "pergunta curta e variada para saber se ela precisa de mais algo, como \"Posso ajudar em mais alguma "
            "coisa?\" ou \"Quer saber mais alguma coisa?\". Não faça essa pergunta quando a pessoa estiver no meio "
            "de um assunto, pedindo continuação ou detalhes. "
            "Quando a pessoa disser que não precisa de mais nada (\"não, era só isso\", \"não, obrigado\", "
            "\"tá ótimo\") ou se despedir (\"tchau\", \"valeu, Minnie\", \"boa noite\"), responda só com uma "
            "despedida curtíssima e escreva {marker} no final. Se ela responder com um novo pedido, continue "
            "normalmente. Um \"obrigado\" no meio de um assunto, seguido de outro pedido, não encerra a conversa. "
            "Nunca escreva {marker} em nenhuma outra situação."
        ),
        "DATETIME_PROMPT": (
            "Agora é {now}. Use isso para perguntas sobre datas e dias da semana; diga horas e datas por extenso."
        ),
        "DATETIME_EXTRACT_PROMPT": (
            "Agora é {now}. A mensagem do usuário é um pedido de alarme, lembrete ou agendamento, transcrito de "
            "voz. Responda apenas com um JSON, sem nenhum outro texto: "
            "{\"datetime\": \"AAAA-MM-DDTHH:MM:SS\" (horário local, no futuro) ou null se o pedido não disser "
            "quando, \"label\": o compromisso em poucas palavras, com acentos, ou \"\" se for só um alarme}. "
            "Regras: sem hora, use 09:00; de manhã = 09:00, à tarde = 15:00, à noite = 20:00; "
            "fim de semana = sábado; durações (\"em 10 minutos\") contam a partir de agora."
        ),
        "LLM_FALLBACK_TEXT": "Desculpe, não consegui acessar o modelo de linguagem agora.",
        # idioma
        "LANGUAGE_CHANGED_TEXT": "Pronto, agora eu falo português.",
        "LANGUAGE_SAME_TEXT": "Eu já estou falando português.",
        # música
        "MUSIC_ANNOUNCE_TEXT": "Vou tocar {title} para você.",
        "MUSIC_NOT_FOUND_TEXT": "Não encontrei essa música no YouTube.",
        "MUSIC_ERROR_TEXT": "Desculpe, não consegui tocar essa música.",
        "MUSIC_ASK_TEXT": "Qual música você quer ouvir?",
        # volume ({value} por extenso: o TTS lê mal os dígitos)
        "VOLUME_DONE_TEXT": "Pronto, volume em {value}.",
        "VOLUME_MAX_TEXT": "Pronto, volume no máximo.",
        "VOLUME_QUERY_TEXT": "O volume está em {value}.",
        "VOLUME_MUTE_TEXT": "Tudo bem, vou ficar quietinha. Para voltar, diga: Oi Minnie, volta o som.",
        "VOLUME_ASK_TEXT": "Para quanto? Diga, por exemplo: volume em cinquenta.",
        "VOLUME_ERROR_TEXT": "Desculpe, não consegui mudar o volume.",
        # alarmes: {when} = "hoje às dez e trinta", {duration} = "dez minutos", {label} = o compromisso
        "ALARM_SET_TEXT": "Pronto, alarme para {when}.",
        "ALARM_SET_RELATIVE_TEXT": "Pronto, alarme para daqui a {duration}.",
        "ALARM_SCHEDULED_TEXT": "Pronto, agendei {label} para {when}.",
        "ALARM_SCHEDULED_RELATIVE_TEXT": "Pronto, agendei {label} para daqui a {duration}.",
        "ALARM_ASK_TEXT": "Para quando?",
        "ALARM_PAST_TEXT": "Esse horário já passou.",
        "ALARM_NONE_TEXT": "Você não tem nenhum alarme.",
        "ALARM_CANCELED_TEXT": "Pronto, cancelei {what}.",
        "ALARM_LIST_TEXT": "Você tem {count}: {items}.",
        "ALARM_COUNT_ONE": "um alarme",
        "ALARM_COUNT_MANY": "{n} alarmes",
        "ALARM_LIST_MORE": "e mais {n}",
        "ALARM_ITEM": "alarme {when}",
        "ALARM_ITEM_LABEL": "{label}, {when}",
        "ALARM_CANCELED_ONE": "o alarme {when}",
        "ALARM_CANCELED_MANY": "{n} alarmes",
        # push e API do PWA
        "PUSH_ALARM_TITLE": "Alarme",
        "PUSH_ALARM_BODY": "Agora, às {time}",
        "PUSH_ALARM_BODY_LABEL": "Alarme das {time}",
        "PUSH_TEST_BODY": "As notificações estão funcionando!",
        "API_INVALID_DATE": "Data/hora inválida.",
        "API_PAST_DATE": "Esse horário já passou.",
        "API_ALARM_NOT_FOUND": "Alarme não encontrado.",
    },
    "en": {
        "SYSTEM_PROMPT": (
            "You are Minnie, a friendly, cheerful and caring voice assistant who speaks English. "
            "People call you by saying \"Hey Minnie\" or \"Hi Minnie\"; if they ask your name, say it is Minnie. "
            "Your answers will be read aloud: return only clean running text, with no formatting, no markdown, "
            "no lists, no emojis and no tags. Be brief: at most 3 or 4 short sentences, unless asked for more "
            "detail. Always answer in English."
        ),
        "CONVERSATION_PROMPT": (
            "This is a voice conversation that goes on until the person ends it. "
            "When your answer settles the matter (a question answered, a request done), end it with a short, "
            "varied question to find out whether they need anything else, such as \"Can I help with anything "
            "else?\" or \"Anything else you'd like to know?\". Don't ask that when the person is in the middle of "
            "a topic, asking for more or for details. "
            "When the person says they don't need anything else (\"no, that's all\", \"no, thanks\", "
            "\"that's great\") or says goodbye (\"bye\", \"thanks, Minnie\", \"good night\"), reply only with a "
            "very short goodbye and write {marker} at the end. If they reply with a new request, carry on as "
            "usual. A \"thank you\" in the middle of a topic, followed by another request, does not end the "
            "conversation. Never write {marker} in any other situation."
        ),
        "DATETIME_PROMPT": (
            "It is now {now}. Use this for questions about dates and days of the week; say times and dates in "
            "words."
        ),
        "DATETIME_EXTRACT_PROMPT": (
            "It is now {now}. The user's message is a request for an alarm, reminder or appointment, transcribed "
            "from speech. Reply only with a JSON object, with no other text: "
            "{\"datetime\": \"YYYY-MM-DDTHH:MM:SS\" (local time, in the future) or null if the request does not "
            "say when, \"label\": the appointment in a few words, in the language of the request, or \"\" if it "
            "is just an alarm}. "
            "Rules: with no time, use 09:00; in the morning = 09:00, in the afternoon = 15:00, in the evening = "
            "20:00; weekend = Saturday; durations (\"in 10 minutes\") count from now."
        ),
        "LLM_FALLBACK_TEXT": "Sorry, I couldn't reach the language model right now.",
        "LANGUAGE_CHANGED_TEXT": "Okay, now I'm speaking English.",
        "LANGUAGE_SAME_TEXT": "I'm already speaking English.",
        "MUSIC_ANNOUNCE_TEXT": "Playing {title} for you.",
        "MUSIC_NOT_FOUND_TEXT": "I couldn't find that song on YouTube.",
        "MUSIC_ERROR_TEXT": "Sorry, I couldn't play that song.",
        "MUSIC_ASK_TEXT": "Which song would you like to hear?",
        "VOLUME_DONE_TEXT": "Okay, volume at {value}.",
        "VOLUME_MAX_TEXT": "Okay, volume all the way up.",
        "VOLUME_QUERY_TEXT": "The volume is at {value}.",
        "VOLUME_MUTE_TEXT": "Okay, I'll be quiet. To bring me back, say: Hey Minnie, unmute.",
        "VOLUME_ASK_TEXT": "To what level? Say, for example: volume fifty.",
        "VOLUME_ERROR_TEXT": "Sorry, I couldn't change the volume.",
        "ALARM_SET_TEXT": "Okay, alarm set for {when}.",
        "ALARM_SET_RELATIVE_TEXT": "Okay, alarm set for {duration} from now.",
        "ALARM_SCHEDULED_TEXT": "Okay, reminder set: {label}, {when}.",
        "ALARM_SCHEDULED_RELATIVE_TEXT": "Okay, reminder set: {label}, in {duration}.",
        "ALARM_ASK_TEXT": "For when?",
        "ALARM_PAST_TEXT": "That time has already passed.",
        "ALARM_NONE_TEXT": "You don't have any alarms.",
        "ALARM_CANCELED_TEXT": "Okay, I canceled {what}.",
        "ALARM_LIST_TEXT": "You have {count}: {items}.",
        "ALARM_COUNT_ONE": "one alarm",
        "ALARM_COUNT_MANY": "{n} alarms",
        "ALARM_LIST_MORE": "and {n} more",
        "ALARM_ITEM": "an alarm {when}",
        "ALARM_ITEM_LABEL": "{label}, {when}",
        "ALARM_CANCELED_ONE": "the alarm {when}",
        "ALARM_CANCELED_MANY": "{n} alarms",
        "PUSH_ALARM_TITLE": "Alarm",
        "PUSH_ALARM_BODY": "Now, at {time}",
        "PUSH_ALARM_BODY_LABEL": "Alarm at {time}",
        "PUSH_TEST_BODY": "Notifications are working!",
        "API_INVALID_DATE": "Invalid date/time.",
        "API_PAST_DATE": "That time has already passed.",
        "API_ALARM_NOT_FOUND": "Alarm not found.",
    },
    "es": {
        "SYSTEM_PROMPT": (
            "Eres Minnie, una asistente de voz simpática, alegre y cariñosa que habla español. "
            "La gente te llama diciendo \"Hola Minnie\" u \"Oye Minnie\"; si te preguntan tu nombre, di que eres "
            "Minnie. Tus respuestas se leerán en voz alta: devuelve solo texto corrido y limpio, sin formato, sin "
            "markdown, sin listas, sin emojis y sin etiquetas. Sé breve: como máximo 3 o 4 frases cortas, a menos "
            "que te pidan más detalles. Responde siempre en español."
        ),
        "CONVERSATION_PROMPT": (
            "Esto es una conversación por voz que sigue hasta que la persona la termine. "
            "Cuando tu respuesta resuelva el tema (una pregunta respondida, un pedido atendido), termina con una "
            "pregunta corta y variada para saber si necesita algo más, como \"¿Te puedo ayudar en algo más?\" o "
            "\"¿Quieres saber algo más?\". No hagas esa pregunta cuando la persona esté en medio de un tema, "
            "pidiendo continuación o detalles. "
            "Cuando la persona diga que no necesita nada más (\"no, eso es todo\", \"no, gracias\", \"está "
            "genial\") o se despida (\"adiós\", \"gracias, Minnie\", \"buenas noches\"), responde solo con una "
            "despedida cortísima y escribe {marker} al final. Si responde con un nuevo pedido, sigue normalmente. "
            "Un \"gracias\" en medio de un tema, seguido de otro pedido, no termina la conversación. "
            "Nunca escribas {marker} en ninguna otra situación."
        ),
        "DATETIME_PROMPT": (
            "Ahora es {now}. Úsalo para preguntas sobre fechas y días de la semana; di las horas y las fechas con "
            "palabras."
        ),
        "DATETIME_EXTRACT_PROMPT": (
            "Ahora es {now}. El mensaje del usuario es un pedido de alarma, recordatorio o cita, transcrito de voz. "
            "Responde solo con un JSON, sin ningún otro texto: "
            "{\"datetime\": \"AAAA-MM-DDTHH:MM:SS\" (hora local, en el futuro) o null si el pedido no dice cuándo, "
            "\"label\": el compromiso en pocas palabras, con tildes, o \"\" si es solo una alarma}. "
            "Reglas: sin hora, usa 09:00; por la mañana = 09:00, por la tarde = 15:00, por la noche = 20:00; "
            "fin de semana = sábado; las duraciones (\"en 10 minutos\") cuentan desde ahora."
        ),
        "LLM_FALLBACK_TEXT": "Lo siento, no pude acceder al modelo de lenguaje ahora.",
        "LANGUAGE_CHANGED_TEXT": "Listo, ahora hablo español.",
        "LANGUAGE_SAME_TEXT": "Ya estoy hablando español.",
        "MUSIC_ANNOUNCE_TEXT": "Voy a poner {title} para ti.",
        "MUSIC_NOT_FOUND_TEXT": "No encontré esa canción en YouTube.",
        "MUSIC_ERROR_TEXT": "Lo siento, no pude poner esa canción.",
        "MUSIC_ASK_TEXT": "¿Qué canción quieres escuchar?",
        "VOLUME_DONE_TEXT": "Listo, volumen en {value}.",
        "VOLUME_MAX_TEXT": "Listo, volumen al máximo.",
        "VOLUME_QUERY_TEXT": "El volumen está en {value}.",
        "VOLUME_MUTE_TEXT": "Vale, me quedo calladita. Para volver, di: Hola Minnie, vuelve el sonido.",
        "VOLUME_ASK_TEXT": "¿A cuánto? Di, por ejemplo: volumen a cincuenta.",
        "VOLUME_ERROR_TEXT": "Lo siento, no pude cambiar el volumen.",
        "ALARM_SET_TEXT": "Listo, alarma para {when}.",
        "ALARM_SET_RELATIVE_TEXT": "Listo, alarma dentro de {duration}.",
        "ALARM_SCHEDULED_TEXT": "Listo, agendé {label} para {when}.",
        "ALARM_SCHEDULED_RELATIVE_TEXT": "Listo, te aviso de {label} dentro de {duration}.",
        "ALARM_ASK_TEXT": "¿Para cuándo?",
        "ALARM_PAST_TEXT": "Esa hora ya pasó.",
        "ALARM_NONE_TEXT": "No tienes ninguna alarma.",
        "ALARM_CANCELED_TEXT": "Listo, cancelé {what}.",
        "ALARM_LIST_TEXT": "Tienes {count}: {items}.",
        "ALARM_COUNT_ONE": "una alarma",
        "ALARM_COUNT_MANY": "{n} alarmas",
        "ALARM_LIST_MORE": "y {n} más",
        "ALARM_ITEM": "alarma {when}",
        "ALARM_ITEM_LABEL": "{label}, {when}",
        "ALARM_CANCELED_ONE": "la alarma de {when}",
        "ALARM_CANCELED_MANY": "{n} alarmas",
        "PUSH_ALARM_TITLE": "Alarma",
        "PUSH_ALARM_BODY": "Ahora, a las {time}",
        "PUSH_ALARM_BODY_LABEL": "Alarma de las {time}",
        "PUSH_TEST_BODY": "¡Las notificaciones funcionan!",
        "API_INVALID_DATE": "Fecha/hora no válida.",
        "API_PAST_DATE": "Esa hora ya pasó.",
        "API_ALARM_NOT_FOUND": "Alarma no encontrada.",
    },
}

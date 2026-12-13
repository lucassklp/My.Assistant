"""
Intents adaptadas de src/intents.py, com normalização do texto (o STT do PoC devolve
pontuação e maiúsculas, que o Vosk original não devolvia).

Os parsers deste arquivo são os do português; os do inglês e do espanhol estão em lang_en.py e lang_es.py
(get_intent escolhe pelo idioma). A troca de idioma ("troca para espanhol", "switch to English",
"habla portugués") e a wake word são reconhecidas em qualquer idioma.
"""
import re
import unicodedata
from dataclasses import dataclass, field
from enum import Enum

import config
import i18n


class Intent(Enum):
    UNRECOGNIZED = -1
    WAKE_UP_WORD = 0
    PLAY = 1
    SEARCH = 2
    RUN = 3
    YES = 4
    NO = 5
    STOP = 6
    VOLUME = 7
    TIME = 8  # parâmetro: "time" (que horas são) | "date" (que dia é hoje)
    ALARM = 9  # parâmetro: "alarm" | "schedule" | "remind" | "maybe" (só é alarme se tiver data/hora)
    ALARM_LIST = 10
    ALARM_CANCEL = 11  # parâmetro: "next" | "last" | "all"
    LANGUAGE = 12  # parâmetro: "pt" | "en" | "es"


@dataclass
class IntentData:
    intent: Intent
    utterance: str
    parameters: list[str] = field(default_factory=list)

    def matches(self, intent: Intent) -> bool:
        return self.intent == intent


def normalize(text: str) -> str:
    """minúsculas, sem acentos, sem pontuação, espaços simples."""
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


# Com o grupo 2 sendo o parâmetro, recuperado do texto original (com acentos) em get_intent.
_PLAY_VERBS = r"toque|toca|tocar|toc[ae] pra mim|coloque|coloca|colocar|bota|bote|botar|poe|ponha|quero ouvir|reproduza|reproduz|play"
_PLAY_OBJ = r"(?:\s+(?:a|uma|o|um)?\s*(?:musica|cancao|som))?(?:\s+(?:de|do|da|pra mim|para mim))?"

dictionary = {
    Intent.PLAY: [re.compile(rf"^(?:minnie\s+)?(?:por favor\s+)?(?:pode\s+)?((?:{_PLAY_VERBS}){_PLAY_OBJ})\b(.*)")],
    # frase curta e inteira: "para" também é preposição; só é usada com música tocando
    Intent.STOP: [re.compile(
        r"^(?:pode\s+)?(?:para|pare|parar|paralisa|chega|desliga|desligar|stop|cancela|cancelar|pausa|pausar)"
        r"(?:\s+(?:a\s+|o\s+)?(?:musica|som|isso|alarme|despertador))?(?:\s+(?:por favor|minnie|mini))?$"
    )],
    Intent.SEARCH: [re.compile(r"^(pesquise sobre|pesquise|pesquisa sobre|pesquisa|procure sobre|procure)\b(.*)")],
    Intent.YES: [re.compile(r"^(sim|claro|com certeza|pode ser|pode|ok)\b")],
    Intent.NO: [re.compile(r"^(nao|de jeito nenhum|de forma alguma|nem pensar|nunca)\b")],
}


def _wake_pattern() -> re.Pattern:
    # cumprimento + nome, com ou sem espaço entre eles ("oi mini", "oimini", "e ai mini")
    # os cumprimentos de todos os idiomas valem sempre ("Olá Minnie", "Hey Minnie", "Hola Minnie")
    words = [*config.WAKE_GREETINGS, *(g for gs in i18n.WAKE_GREETINGS.values() for g in gs)]
    words = sorted({normalize(w) for w in words if normalize(w)}, key=len, reverse=True)
    greets = "|".join(re.escape(g).replace(r"\ ", r"\s*") for g in words)
    names = "|".join(re.escape(normalize(n)) for n in config.WAKE_NAMES)
    return re.compile(rf"\b(?:{greets})\s*(?:{names})\b")


_WAKE_RE = _wake_pattern()


def find_wake_word(text: str) -> tuple[bool, str]:
    """
    Procura a wake word ("oi minnie", "hey minnie", "hola minnie") no texto normalizado.
    Retorna (encontrou, restante_depois_da_wake_word). O restante preserva o texto original
    o máximo possível para ser usado como comando ("oi minnie, pesquise sobre a lua").
    """
    norm = normalize(text)
    m = _WAKE_RE.search(norm)
    if not m:
        return False, ""
    return True, _original_tail(text, norm[m.end():])


def _original_tail(text: str, tail_norm: str) -> str:
    """Trecho final do texto original (com acentos) com o mesmo número de palavras de tail_norm."""
    n = len(tail_norm.split())
    rest = " ".join(text.split()[-n:]) if n else ""
    return rest.strip(" ,.!?")


def get_intent(utterance: str, lang: str = "pt") -> IntentData:
    norm = normalize(utterance)
    code = parse_language(norm)  # em qualquer idioma: o STT pode estar no idioma antigo
    if code is not None:
        return IntentData(Intent.LANGUAGE, utterance, [code])
    if (mod := i18n.module(lang)) is not None:
        return mod.get_intent(norm, utterance)
    clock = parse_clock(norm)  # antes de PLAY: "coloca um alarme às 7" não é música
    if clock is not None:
        return IntentData(clock[0], utterance, clock[1:])
    volume = parse_volume(norm)  # antes de PLAY: "coloca o volume em 50" não é música
    if volume is not None:
        return IntentData(Intent.VOLUME, utterance, [volume])
    for intent, regexes in dictionary.items():
        for regex in regexes:
            m = regex.match(norm)
            if m:
                params = []
                if intent == Intent.SEARCH and m.lastindex and m.lastindex >= 2:
                    params = [m.group(2).strip()]
                elif intent == Intent.PLAY:
                    params = [_original_tail(utterance, m.group(2))]
                return IntentData(intent, utterance, params)
    return IntentData(Intent.UNRECOGNIZED, utterance)


_NUMBER_WORDS = {
    "zero": 0, "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6,
    "sete": 7, "oito": 8, "nove": 9, "dez": 10, "onze": 11, "doze": 12, "treze": 13, "quatorze": 14,
    "catorze": 14, "quinze": 15, "dezesseis": 16, "dezasseis": 16, "dezessete": 17, "dezoito": 18,
    "dezenove": 19, "vinte": 20, "trinta": 30, "quarenta": 40, "cinquenta": 50, "sessenta": 60,
    "setenta": 70, "oitenta": 80, "noventa": 90, "cem": 100, "cento": 100,
}


def parse_number(text: str) -> int | None:
    """Primeiro número do texto normalizado, em dígitos ("50") ou por extenso ("setenta e cinco")."""
    words = re.sub(r"\bum (?:pouco|pouquinho)\b", " ", text).split()
    for i, w in enumerate(words):
        if w.isdigit():
            return int(w)
        if w in _NUMBER_WORDS:
            total = _NUMBER_WORDS[w]
            j = i + 1
            while j + 1 < len(words) and words[j] == "e" and words[j + 1] in _NUMBER_WORDS:
                total += _NUMBER_WORDS[words[j + 1]]
                j += 2
            return total
    return None


_UNITS = [
    "zero", "um", "dois", "três", "quatro", "cinco", "seis", "sete", "oito", "nove", "dez", "onze", "doze",
    "treze", "catorze", "quinze", "dezesseis", "dezessete", "dezoito", "dezenove",
]
_TENS = ["", "", "vinte", "trinta", "quarenta", "cinquenta", "sessenta", "setenta", "oitenta", "noventa"]
_HUNDREDS = ["", "cento", "duzentos", "trezentos", "quatrocentos", "quinhentos", "seiscentos", "setecentos",
             "oitocentos", "novecentos"]


def number_to_words(n: int, feminine: bool = False) -> str:
    """
    Por extenso, para o TTS (que lê mal os dígitos): 75 -> "setenta e cinco", 2026 -> "dois mil e vinte e seis".
    feminine: "uma"/"duas" no fim ("duas horas", "vinte e uma horas").
    """
    n = max(int(n), 0)
    if n < 20:
        words = _UNITS[n]
    elif n < 100:
        tens, unit = divmod(n, 10)
        words = _TENS[tens] + (f" e {_UNITS[unit]}" if unit else "")
    elif n == 100:
        words = "cem"
    elif n < 1000:
        hundreds, rest = divmod(n, 100)
        words = _HUNDREDS[hundreds] + (f" e {number_to_words(rest)}" if rest else "")
    else:
        thousands, rest = divmod(n, 1000)
        words = "mil" if thousands == 1 else f"{number_to_words(thousands)} mil"
        if rest:
            words += f" e {number_to_words(rest)}" if rest < 100 or rest % 100 == 0 else f" {number_to_words(rest)}"
    if feminine:
        words = re.sub(r"\bum$", "uma", words)
        words = re.sub(r"\bdois$", "duas", words)
    return words


def say_number(n: int, lang: str = "pt", feminine: bool = False) -> str:
    """Número por extenso no idioma (o TTS lê mal os dígitos)."""
    mod = i18n.module(lang)
    return mod.number_to_words(n, feminine) if mod else number_to_words(n, feminine)


# --- troca de idioma (qualquer idioma) ------------------------------------------------------
# Só a frase inteira de troca: "troca para espanhol", "fala em inglês comigo", "idioma português",
# "switch to Spanish", "speak English please", "cambia a inglés", "habla portugués", "en español, por favor".
# "como se diz obrigado em inglês" não é troca (sobram palavras fora do vocabulário abaixo).
_LANG_NAMES = {
    "pt": {"portugues", "portuguesa", "portuguese", "brasileiro"},
    "en": {"ingles", "inglesa", "english"},
    "es": {"espanhol", "espanhola", "espanol", "spanish", "castelhano", "castellano"},
}
_LANG_VERBS = {
    # pt
    "troca", "trocar", "troque", "muda", "mudar", "mude", "altera", "alterar", "altere", "passa", "passar",
    "passe", "fala", "falar", "fale", "coloca", "colocar", "coloque", "bota", "botar", "poe", "usa", "usar",
    "configura", "configurar", "vamos", "conversa", "conversar", "responde", "responda", "responder",
    # en
    "switch", "change", "speak", "talk", "set", "use", "go", "let", "answer", "reply", "respond",
    # es
    "cambia", "cambiar", "cambie", "pasa", "pasar", "pase", "habla", "hablar", "hable", "pon", "poner",
    "ponte", "contesta",
}
_LANG_NOUNS = {"idioma", "lingua", "linguagem", "language", "lengua", "idiomas"}
_LANG_PREPS = {"em", "in", "en"}  # "em espanhol", "in English", "en español": troca mesmo sem verbo
_LANG_FILLER = {
    "para", "pra", "pro", "no", "na", "o", "a", "ao", "os", "as", "de", "do", "da", "to", "into", "the", "el",
    "al", "la", "del", "agora", "now", "ahora", "comigo", "conmigo", "with", "me", "only", "so", "solo",
    "sempre", "always", "siempre", "minnie", "mini", "por", "favor", "please", "pode", "can", "could", "you",
    "puedes", "podrias", "voce", "tu", "seu", "sua", "your", "su", "meu", "my", "mi", "s", "us", "partir",
    "diante", "adelante", "from", "on", "ok", "okay", "then", "entao", "entonces", "lets",
}


def parse_language(norm: str) -> str | None:
    """Código do idioma pedido ("pt", "en", "es"), se a frase inteira for um pedido de troca."""
    words = norm.split()
    found = {code for code, names in _LANG_NAMES.items() for w in words if w in names}
    if len(found) != 1:
        return None
    names = _LANG_NAMES[next(iter(found))]
    rest = [w for w in words if w not in names]
    if any(w not in _LANG_VERBS | _LANG_NOUNS | _LANG_PREPS | _LANG_FILLER for w in rest):
        return None
    has_prep = any(words[i] in _LANG_PREPS and words[i + 1] in names for i in range(len(words) - 1))
    if not (has_prep or any(w in _LANG_VERBS | _LANG_NOUNS for w in rest)):
        return None
    return next(iter(found))


# --- volume ---------------------------------------------------------------------------------
# parse_volume devolve o parâmetro da intent VOLUME:
#   "30" = valor final (0-100) | "+" / "-" = um passo (VOLUME_STEP) | "unmute" = volta do mudo
#   "?" = pergunta o volume atual | "" = pedido sem valor ("muda o volume") | None = não é volume
# A lista de frases aceitas está no README (seção Volume).
# inclui a 1ª pessoa ("abaixo", "aumento"): o STT às vezes escreve assim o imperativo
_V_DOWN = r"abaixa|abaixar|abaixe|abaixo|baixa|baixar|baixe|diminui|diminuir|diminua|diminuo|reduz|reduzir|reduza|reduzo"
_V_UP = r"aumenta|aumentar|aumente|aumento|sobe|subir|suba|subo|levanta|levantar|levante|levanto|eleva|elevar|eleve"
_V_SET = (
    r"muda|mudar|mude|coloca|colocar|coloque|bota|botar|bote|poe|ponha|deixa|deixar|deixe|ajusta|ajustar|ajuste|"
    r"define|definir|defina|regula|regular|regule|altera|alterar|altere|configura|configurar|configure|"
    r"troca|trocar|troque|quero|queria"
)
_V_ADV = r"um pouco|um pouquinho|so um pouco|so um pouquinho|so|mais|ai|bem|bastante|muito|de novo|mais um pouco"
_V_PREFIX = re.compile(
    r"^(?:minnie|mini|por favor|voce|ai|entao|e|pode|poderia|podia|consegue|conseguiria|"
    r"quero que|queria que|da pra|da para|tem como)\s+"
)
_V_SUFFIX = re.compile(r"\s+(?:por favor|minnie|mini|ai|agora|tá|ta|ok)$")
_V_QUERY = re.compile(
    r"^(?:qual|quanto|como|em quanto|em que)\b.*\b(?:volume|som)\b|^(?:o\s+)?volume\s+(?:esta|ta)\s+em\s+quanto"
)
_V_UNMUTE = re.compile(
    r"^(?:(?:tira|tirar|tire|sai|sair|saia)\s+do\s+(?:mudo|silencio|modo silencioso)|desmuta|desmutar|desmute|"
    r"(?:volta|voltar|volte|liga|ligar|ligue|devolve|devolva)\s+(?:o\s+|ao\s+|a\s+)?(?:som|volume|audio)|"
    r"(?:volta|voltar|volte)\s+a\s+falar)\b"
)
_V_MUTE = re.compile(
    r"^(?:(?:fica|fique|ficar)\s+(?:muda|mudo|mudinha|em silencio|calada|caladinha)|"
    r"(?:silencia|silenciar|silencie|muta|mutar|mute|emudece|emudecer)|"
    r"(?:zera|zerar|zere|tira|tirar|tire)\s+(?:o\s+|todo o\s+)?(?:som|volume|audio)|"
    r"(?:coloca|colocar|coloque|bota|botar|bote|poe|ponha|deixa|deixar|deixe|entra|entrar|entre|modo)"
    r"\s+(?:no\s+|em\s+|o\s+)?(?:modo\s+)?(?:mudo|silencioso|silencio)|modo\s+(?:mudo|silencioso))\b"
)
_V_LOUDER = re.compile(r"^(?:(?:fala|fale|falar|fica|fique|deixa|toca|canta)\s+)?mais\s+(alto|forte|baixo|baixinho)$")
_V_MAIN = re.compile(
    rf"^(?:(?:(?P<down>{_V_DOWN})|(?P<up>{_V_UP})|(?P<set>{_V_SET}))(?:\s+(?:{_V_ADV}))*\s+)?"
    r"(?:(?:o|a|esse|essa|este|esta)\s+)?(?P<obj>volume|som|musica|audio)\b(?P<rest>.*)$"
)
_V_BARE = re.compile(  # sem objeto: "abaixa um pouco", "aumenta para trinta", "aumenta tudo"
    rf"^(?:(?P<down>{_V_DOWN})|(?P<up>{_V_UP}))(?P<adv>(?:\s+(?:{_V_ADV}))*)"
    r"(?:\s+(?:(?:para|pra|ate|em|no|pro|ao)\s+)?(?P<rest>.+))?$"
)


def _volume_value(rest: str, down: bool) -> str | None:
    """Valor pedido no resto da frase ("para trinta", "no máximo"), ou None."""
    if re.search(r"\b(?:maximo|maxima|no talo)\b", rest):
        return "100"
    if not down and re.search(r"\b(?:total|tudo|todo)\b", rest):
        return "100"
    if re.search(r"\b(?:minimo|minima)\b", rest):
        return str(config.VOLUME_MIN_LEVEL)
    if re.search(r"\b(?:mudo|silencio)\b", rest):
        return "0"
    n = parse_number(rest)
    if n is not None:
        return str(max(0, min(100, n)))
    if re.search(r"\bmais (?:alto|forte)\b", rest):
        return "+"
    if re.search(r"\bmais (?:baixo|baixinho)\b", rest):
        return "-"
    return None


def parse_volume(norm: str) -> str | None:
    t = norm
    while m := _V_PREFIX.match(t):
        t = t[m.end():]
    while m := _V_SUFFIX.search(t):
        t = t[:m.start()]
    if _V_QUERY.match(t):
        return "?"
    if _V_UNMUTE.match(t):
        return "unmute"
    if _V_MUTE.match(t):
        return "0"
    if m := _V_LOUDER.match(t):
        return "+" if m.group(1) in ("alto", "forte") else "-"
    if m := _V_MAIN.match(t):
        down, up, rest = bool(m.group("down")), bool(m.group("up")), m.group("rest")
        value = _volume_value(rest, down)
        if m.group("obj") != "volume" and not (down or up):
            return value  # "som"/"música" só com valor: "bota o som do Djavan" é música
        if value is not None:
            return value
        if down or up:
            return "-" if down else "+"
        if re.search(r"\b(?:muito|bem|meio|ta|esta)\s+alto\b|\balto demais\b", rest):
            return "-"  # "o volume tá muito alto"
        if re.search(r"\b(?:muito|bem|meio|ta|esta)\s+baixo\b|\bbaixo demais\b", rest):
            return "+"
        return "" if (m.group("set") or not rest.strip()) else None
    if m := _V_BARE.match(t):
        if m.group("rest"):
            return _volume_value(m.group("rest"), bool(m.group("down")))
        return "-" if m.group("down") else "+"
    return None


# --- horas, data e agendamentos ---------------------------------------------------------------
# parse_clock devolve (Intent, parâmetro) ou None. Quem entende a data/hora do agendamento é o
# timeparse.py (e a LLM, quando ele não entende); aqui só se reconhece o tipo de pedido.
def strip_polite(norm: str) -> str:
    """Tira "pode", "por favor", "minnie"... do começo e do fim (mesmas regras do volume)."""
    while m := _V_PREFIX.match(norm):
        norm = norm[m.end():]
    while m := _V_SUFFIX.search(norm):
        norm = norm[:m.start()]
    return norm


_C_TIME = re.compile(
    r"\bque horas?\s+(?:sao|e|tem|ta|esta|seria)\b"
    r"|^(?:me\s+)?(?:diz|diga|dizer|fala|fale|falar|informa|informe|informar|da|de|ve|veja)\s+"
    r"(?:pra mim\s+|para mim\s+)?(?:a|as|que)\s+horas?\b"
    r"|^(?:qual|que)\s+(?:e\s+)?o\s+horario\b|^(?:a|as)?\s*horas?$|^hora certa$"
    r"|^(?:sabe|voce sabe)\s+(?:me\s+)?(?:dizer\s+)?(?:que\s+|as\s+)?horas?\b"
)
_C_DATE = re.compile(
    r"\bque dia\s+(?:da semana\s+)?(?:e|eh|ta|esta|sera)\s+hoje\b|\bhoje\s+(?:e|eh)\s+(?:que\s+)?dia\b"
    r"|\bqual\s+(?:e\s+)?a\s+data\s+(?:de\s+)?hoje\b|^(?:qual\s+(?:e\s+)?a\s+)?data\s+de\s+hoje$"
    r"|\bque\s+data\s+(?:e|eh)\s+hoje\b|^(?:me\s+)?(?:diz|diga|fala|fale)\s+a\s+data\b"
    r"|\bem que dia (?:estamos|a gente esta|nos estamos)\b|^que dia e hoje\b"
)
_C_NOUN = (
    r"(?:alarmes?|despertador(?:es)?|lembretes?|timers?|temporizador(?:es)?|cronometros?|"
    r"compromissos?|agendamentos?|eventos?|agenda)"
)
_C_LIST = re.compile(
    rf"^(?:quais|qual|que)\s+(?:sao\s+|e\s+)?(?:os\s+|as\s+|o\s+|a\s+)?(?:meus\s+|minhas\s+|meu\s+|minha\s+)?"
    rf"(?:proximos?\s+)?{_C_NOUN}\b"
    rf"|^(?:eu\s+)?(?:tenho|tem|existe|ha)\s+(?:algum\s+|alguma\s+|algum\s+|uns\s+)?{_C_NOUN}"
    rf"|^(?:me\s+)?(?:lista|listar|liste|mostra|mostre|fala|fale|diz|diga|le|leia)\s+(?:os\s+|as\s+|a\s+|o\s+)?"
    rf"(?:meus\s+|minhas\s+|minha\s+|meu\s+)?{_C_NOUN}"
)
_C_CANCEL = re.compile(
    r"^(?:cancela|cancelar|cancele|apaga|apagar|apague|remove|remover|remova|exclui|excluir|exclua|"
    r"deleta|deletar|delete|tira|tirar|tire|desativa|desativar|desative|desmarca|desmarcar|desmarque|"
    r"desliga|desligar|desligue)\s+"
    r"(?P<all>(?:todos\s+os|todas\s+as|tudo)\s+)?(?:(?:os|as|o|a|meu|meus|minha|minhas)\s+)*"
    rf"(?P<which>proximo\s+|ultimo\s+)?(?P<noun>{_C_NOUN})\b"
)
_C_SET = re.compile(
    r"^(?:(?:me\s+)?(?:coloca|colocar|coloque|bota|botar|bote|poe|por|ponha|cria|criar|crie|faz|fazer|faca|"
    r"define|definir|defina|programa|programar|programe|liga|ligar|ligue|ativa|ativar|ative|seta|setar|"
    r"adiciona|adicionar|adicione|marca|marcar|marque|quero|queria|preciso\s+de)\s+(?:(?:um|uma|o|a|novo)\s+)*)?"
    r"(?P<alarm>alarme|despertador|lembrete|timer|temporizador|cronometro)\b"
    r"|^(?P<schedule>agende|agenda|agendar|marca|marcar|marque)\b"
    r"|^(?:me\s+)?(?P<wake>acorda|acorde|acordar|desperta|desperte|despertar)(?:\s+me)?\b"
    r"|^(?:me\s+)?(?P<remind>lembra|lembre|lembrar|avisa|avise|avisar|chama|chame|chamar)(?:\s+me)?"
    r"(?:\s+(?P<de>de|para|pra))?\b"
)
ALARM_CMD_RE = _C_SET  # usado pelo timeparse para saber onde o comando termina


def parse_clock(norm: str) -> tuple | None:
    t = strip_polite(norm)
    if _C_TIME.search(t):
        return Intent.TIME, "time"
    if _C_DATE.search(t):
        return Intent.TIME, "date"
    if _C_LIST.match(t):
        return Intent.ALARM_LIST, ""
    if m := _C_CANCEL.match(t):
        plural = m.group("noun").endswith("s") or m.group("noun") == "agenda"
        which = "all" if m.group("all") or plural else "last" if (m.group("which") or "").startswith("ultimo") else "next"
        return Intent.ALARM_CANCEL, which
    if m := _C_SET.match(t):
        if m.group("alarm"):
            return Intent.ALARM, "alarm"
        if m.group("schedule"):
            return Intent.ALARM, "schedule"
        if m.group("wake"):
            return Intent.ALARM, "alarm"
        return Intent.ALARM, "remind" if m.group("de") else "maybe"
    return None

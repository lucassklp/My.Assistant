"""
Intents adaptadas de src/intents.py, com normalização do texto (o STT do PoC devolve
pontuação e maiúsculas, que o Vosk original não devolvia).
"""
import re
import unicodedata
from dataclasses import dataclass, field
from enum import Enum

import config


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
        r"(?:\s+(?:a\s+)?(?:musica|som|isso))?(?:\s+(?:por favor|minnie|mini))?$"
    )],
    Intent.SEARCH: [re.compile(r"^(pesquise sobre|pesquise|pesquisa sobre|pesquisa|procure sobre|procure)\b(.*)")],
    Intent.YES: [re.compile(r"^(sim|claro|com certeza|pode ser|pode|ok)\b")],
    Intent.NO: [re.compile(r"^(nao|de jeito nenhum|de forma alguma|nem pensar|nunca)\b")],
}


def _wake_pattern() -> re.Pattern:
    # cumprimento + nome, com ou sem espaço entre eles ("oi mini", "oimini", "e ai mini")
    greets = "|".join(re.escape(normalize(g)).replace(r"\ ", r"\s*") for g in config.WAKE_GREETINGS)
    names = "|".join(re.escape(normalize(n)) for n in config.WAKE_NAMES)
    return re.compile(rf"\b(?:{greets})\s*(?:{names})\b")


_WAKE_RE = _wake_pattern()


def find_wake_word(text: str) -> tuple[bool, str]:
    """
    Procura a wake word ("oi minnie", "hey minnie", "e aí minnie") no texto normalizado.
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


def get_intent(utterance: str) -> IntentData:
    norm = normalize(utterance)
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


def number_to_words(n: int) -> str:
    """0-100 por extenso, para o TTS (que lê mal os dígitos): 75 -> "setenta e cinco"."""
    if n >= 100:
        return "cem"
    if n < 20:
        return _UNITS[max(n, 0)]
    tens, unit = divmod(n, 10)
    return _TENS[tens] + (f" e {_UNITS[unit]}" if unit else "")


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

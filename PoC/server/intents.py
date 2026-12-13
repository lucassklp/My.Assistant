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

# "abaixa o volume para 30", "volume em cinquenta", "aumenta um pouco o volume", "volume no máximo".
# Precisa da palavra "volume"; vem antes de PLAY ("coloca o volume em 50" não é música).
_VOLUME_DOWN = r"abaixa|abaixar|abaixe|baixa|baixar|baixe|diminui|diminuir|diminua|reduz|reduza|reduzir"
_VOLUME_UP = r"aumenta|aumentar|aumente|sobe|subir|suba|levanta|levantar|levante"
_VOLUME_SET = r"muda|mudar|mude|coloca|colocar|coloque|bota|botar|bote|poe|ponha|deixa|deixar|deixe|ajusta|ajustar|ajuste|define|definir|defina"
_VOLUME_RE = re.compile(
    rf"^(?:minnie\s+)?(?:por favor\s+)?(?:pode\s+)?(?:({_VOLUME_DOWN})|({_VOLUME_UP})|(?:{_VOLUME_SET}))?"
    r"(?:\s+(?:um pouco|um pouquinho|mais|o|a))*\s*volume\b(.*)"
)

dictionary = {
    Intent.VOLUME: [_VOLUME_RE],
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
    for intent, regexes in dictionary.items():
        for regex in regexes:
            m = regex.match(norm)
            if m:
                params = []
                if intent == Intent.SEARCH and m.lastindex and m.lastindex >= 2:
                    params = [m.group(2).strip()]
                elif intent == Intent.PLAY:
                    params = [_original_tail(utterance, m.group(2))]
                elif intent == Intent.VOLUME:
                    params = _volume_params(m)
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


def _volume_params(m: re.Match) -> list[str]:
    """["30"] (valor absoluto), ["+"] / ["-"] (um passo para cima/baixo) ou [] (não deu para saber)."""
    rest = m.group(3)
    if re.search(r"\bmaximo\b", rest):
        return ["100"]
    if re.search(r"\bminimo\b", rest):
        return ["0"]
    n = parse_number(rest)
    if n is not None:
        return [str(max(0, min(100, n)))]
    if m.group(1):
        return ["-"]
    if m.group(2):
        return ["+"]
    return []

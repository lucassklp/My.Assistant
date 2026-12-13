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

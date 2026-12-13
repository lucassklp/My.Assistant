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


dictionary = {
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
    rest_norm = norm[m.end():].strip()
    # recupera o trecho original (com acentos) correspondente ao restante
    words_rest = len(rest_norm.split())
    original_words = text.split()
    rest = " ".join(original_words[-words_rest:]) if words_rest else ""
    return True, rest.strip(" ,.!?")


def get_intent(utterance: str) -> IntentData:
    norm = normalize(utterance)
    for intent, regexes in dictionary.items():
        for regex in regexes:
            m = regex.match(norm)
            if m:
                params = [m.group(2).strip()] if intent == Intent.SEARCH and m.lastindex and m.lastindex >= 2 else []
                return IntentData(intent, utterance, params)
    return IntentData(Intent.UNRECOGNIZED, utterance)

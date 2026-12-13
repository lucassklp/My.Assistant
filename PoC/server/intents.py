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


def find_wake_word(text: str) -> tuple[bool, str]:
    """
    Procura a wake word no texto (normalizado).
    Retorna (encontrou, restante_depois_da_wake_word) — o restante preserva o texto original
    o máximo possível para ser usado como comando ("testando, pesquise sobre a lua").
    """
    norm = normalize(text)
    for word in config.WAKE_WORDS:
        w = normalize(word)
        m = re.search(rf"\b{re.escape(w)}\b", norm)
        if m:
            rest_norm = norm[m.end():].strip()
            # tenta recuperar o trecho original (com acentos) correspondente ao restante
            words_rest = len(rest_norm.split())
            original_words = text.split()
            rest = " ".join(original_words[-words_rest:]) if words_rest else ""
            return True, rest.strip(" ,.!?")
    return False, ""


def get_intent(utterance: str) -> IntentData:
    norm = normalize(utterance)
    for intent, regexes in dictionary.items():
        for regex in regexes:
            m = regex.match(norm)
            if m:
                params = [m.group(2).strip()] if intent == Intent.SEARCH and m.lastindex and m.lastindex >= 2 else []
                return IntentData(intent, utterance, params)
    return IntentData(Intent.UNRECOGNIZED, utterance)

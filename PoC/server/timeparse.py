"""
Datas e horas faladas, no fuso config.TIMEZONE.

Entender (parse): "alarme em 10 segundos", "daqui a uma hora e meia", "às 7 da manhã",
"agende dentista na próxima quarta às 10h", "me lembra de pagar a conta dia 20 ao meio-dia".
Os casos comuns são resolvidos aqui, sem latência; o que este parser não entender a sessão
manda para a LLM (llm.extract_datetime).

Falar (say_*): por extenso, porque o TTS lê mal os dígitos ("às dez e trinta", "dois mil e vinte e seis").

Tudo aqui é do português; com lang="en"/"es" as funções repassam para lang_en.py / lang_es.py
(lang=None = o idioma atual, i18n.current()).
"""
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import config
import i18n
from intents import ALARM_CMD_RE, _NUMBER_WORDS, _V_PREFIX, _V_SUFFIX, normalize, number_to_words

TZ = ZoneInfo(config.TIMEZONE)

WEEKDAYS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]
MONTHS = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
          "novembro", "dezembro"]
_WD_NORM = {"segunda": 0, "terca": 1, "quarta": 2, "quinta": 3, "sexta": 4, "sabado": 5, "domingo": 6}
_MONTH_NORM = {normalize(m): i + 1 for i, m in enumerate(MONTHS)}
_PERIOD_HOUR = {"manha": 9, "tarde": 15, "noite": 20, "madrugada": 3}


def now() -> datetime:
    return datetime.now(TZ)


# --- números ------------------------------------------------------------------------------
_TENS_W = "vinte|trinta|quarenta|cinquenta|sessenta|setenta|oitenta|noventa"
_UNIT_W = "um|uma|dois|duas|tres|quatro|cinco|seis|sete|oito|nove"
_ALL_W = "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True))
# "vinte e cinco" é um número; "dez e quinze" são dois (10h15), por isso só dezena + unidade se juntam
N = rf"(?:\d+|(?:{_TENS_W})(?:\s+e\s+(?:{_UNIT_W}))?\b|(?:{_ALL_W})\b)"


def _num(text: str) -> float:
    text = text.strip()
    if text in ("meia", "meio"):
        return 0.5
    if text.isdigit():
        return int(text)
    return sum(_NUMBER_WORDS[w] for w in text.split() if w in _NUMBER_WORDS)


# --- expressões ---------------------------------------------------------------------------
_REL_UNITS = {"seg": 1, "segundo": 1, "min": 60, "minuto": 60, "hora": 3600, "h": 3600, "hr": 3600,
              "dia": 86400, "semana": 604800}
_UNIT = r"(?:segundos?|seg|minutos?|min|mins|horas?|hrs?|h|dias?|semanas?)"
_REL_PART = rf"(?:(?:{N}|meia|meio)\s+{_UNIT}(?:\s+e\s+(?:meia|meio))?)"
_REL_PART_G = re.compile(rf"(?P<n>{N}|meia|meio)\s+(?P<u>{_UNIT})(?P<half>\s+e\s+(?:meia|meio))?")
_REL_STRONG = re.compile(
    rf"\b(?:em|daqui\s+a|daqui|dentro\s+de|apos|depois\s+de|para|pra|daqui\s+uns|daqui\s+umas)\s+"
    rf"(?:(?:uns|umas|mais)\s+)?{_REL_PART}(?:\s+(?:e\s+)?{_REL_PART})*\b"
)
_REL_WEAK = re.compile(rf"\b(?:(?:de|por|durante)\s+)?{_REL_PART}(?:\s+(?:e\s+)?{_REL_PART})*\b")

_PERIOD = r"(?:\s+(?:da|de|a|na|pela)\s+(?P<period>manha|tarde|noite|madrugada))?"
_ABS_AT = re.compile(
    rf"\b(?:(?:para|pra|ate|la|lá)\s+)?(?:as|a|ao|pelas|pela|pras)\s+(?P<h>{N})(?:\s+(?:h|hs|hrs?|horas?))?"
    rf"(?:\s+(?:e\s+)?(?P<m>{N}|meia)(?:\s+(?:min|minutos?))?)?{_PERIOD}"
)
_ABS_H = re.compile(rf"\b(?P<h>\d{{1,2}})\s+(?:h|hs|hrs?|horas)(?:\s+(?:e\s+)?(?P<m>\d{{1,2}}))?{_PERIOD}")
_ABS_NOON = re.compile(
    rf"\b(?:(?:para|pra|ate)\s+)?(?:(?:ao|a|o|lá\s+pelo|pelo)\s+)?(?P<noon>meio\s+dia|meia\s+noite)"
    rf"(?:\s+e\s+(?P<m>{N}|meia))?"
)
_DATE_REL = re.compile(
    r"\b(?:(?:para|pra|ate)\s+)?(?:(?P<dda>depois\s+de\s+amanha)|(?P<tom>amanha)|(?P<today>hoje))\b"
    r"(?:\s+(?:de|a|na|pela|a)\s+(?P<period>manha|tarde|noite|madrugada))?(?:\s+(?P<cedo>cedo|cedinho))?"
)
_DATE_WD = re.compile(
    r"\b(?:(?:na|no|nesta|neste|nessa|nesse|esta|este|essa|esse|para|pra|ate|a|o)\s+)*"
    r"(?P<next>(?:proxima|proximo)\s+)?(?P<wd>segunda|terca|quarta|quinta|sexta|sabado|domingo)(?:\s+feira)?"
    r"(?P<next2>\s+que\s+vem)?(?:\s+(?:de|a|na|pela)\s+(?P<period>manha|tarde|noite))?"
)
_MONTHS_RE = "|".join(_MONTH_NORM)
_DATE_DAY = re.compile(
    rf"\b(?:(?:no|para|pra|ate|em)\s+)?dia\s+(?P<d>{N}|primeiro)(?:\s+de\s+(?P<mon>{_MONTHS_RE}))?"
    rf"(?:\s+de\s+(?P<y>\d{{4}}))?"
)
_DATE_DAY_MON = re.compile(
    rf"\b(?:(?:no|para|pra|ate|em)\s+)?(?P<d>{N}|primeiro)\s+de\s+(?P<mon>{_MONTHS_RE})(?:\s+de\s+(?P<y>\d{{4}}))?"
)
# palavras de ligação que sobram em volta do compromisso ("para", "de", "às"...)
_EDGE_START = {"para", "pra", "pro", "de", "do", "da", "que", "e", "em", "no", "na", "ate", "as"}
_EDGE_END = {"para", "pra", "pro", "de", "do", "da", "que", "e", "em", "no", "na", "ate", "as", "a", "o", "os",
             "pelas", "pela", "por", "um", "uma", "favor", "minnie", "mini"}


@dataclass
class Parsed:
    when: datetime | None  # None = não achou data/hora
    label: str  # o compromisso, com acentos ("reunião com o João"); "" se não houver
    relative: float | None = None  # segundos, se foi dito como duração ("em 10 minutos")
    past: bool = False  # data/hora explícita que já passou ("hoje às 7" às 9h)


class _Text:
    """Texto normalizado + de qual palavra original veio cada palavra (para recuperar os acentos)."""

    def __init__(self, text: str, edge_start: set[str] = _EDGE_START, edge_end: set[str] = _EDGE_END):
        self.edge_start, self.edge_end = edge_start, edge_end
        self.orig = text.split()
        words, origin = [], []
        for i, tok in enumerate(self.orig):
            n = normalize(tok)
            n = re.sub(r"(?<=\d)(?=[a-z])|(?<=[a-z])(?=\d)", " ", n)  # "10h30" -> "10 h 30"
            for w in n.split():
                words.append(w)
                origin.append(i)
        self.words, self.origin = words, origin
        self.norm = " ".join(words)
        self.starts, pos = [], 0
        for w in words:
            self.starts.append(pos)
            pos += len(w) + 1
        self.used: list[tuple[int, int]] = []

    def free(self, start: int, end: int) -> bool:
        return all(end <= a or start >= b for a, b in self.used)

    def find(self, regex: re.Pattern, start: int = 0) -> re.Match | None:
        """1º match que não sobrepõe o que já foi consumido; marca como consumido."""
        for m in regex.finditer(self.norm, start):
            if m.end() > m.start() and self.free(m.start(), m.end()):
                self.used.append((m.start(), m.end()))
                return m
        return None

    def leftover(self) -> str:
        """Palavras não consumidas (o compromisso), sem as de ligação nas pontas, com o texto original."""
        keep = [i for i, s in enumerate(self.starts) if self.free(s, s + len(self.words[i]))]
        while keep and self.words[keep[0]] in self.edge_start:
            keep.pop(0)
        while keep and self.words[keep[-1]] in self.edge_end:
            keep.pop()
        if keep and keep[-1] - keep[0] + 1 != len(keep):  # buracos: só a 1ª sequência contínua
            run = [keep[0]]
            for i in keep[1:]:
                if i != run[-1] + 1:
                    break
                run.append(i)
            keep = run
            while keep and self.words[keep[-1]] in self.edge_end:
                keep.pop()
        toks = sorted({self.origin[i] for i in keep})
        return " ".join(self.orig[i] for i in toks).strip(" ,.!?;:")


def _consume_command(t: _Text) -> None:
    """Marca "pode", "minnie", "coloca um alarme", "me lembra de"... como consumidos."""
    pos = 0
    while m := _V_PREFIX.match(t.norm[pos:]):
        pos += m.end()
    if m := ALARM_CMD_RE.match(t.norm[pos:]):
        pos += m.end()
    if pos:
        t.used.append((0, pos))
    if m := _V_SUFFIX.search(t.norm):
        t.used.append((m.start(), len(t.norm)))


def _relative_seconds(span: str) -> float:
    total = 0.0
    for m in _REL_PART_G.finditer(span):
        unit = m.group("u").rstrip("s")
        secs = _REL_UNITS.get(unit, _REL_UNITS.get(unit[:3], 0))
        total += (_num(m.group("n")) + (0.5 if m.group("half") else 0)) * secs
    return total


def _hour(h: int, period: str | None) -> int:
    if period in ("tarde", "noite") and h < 12:
        return h + 12
    if period in ("manha", "madrugada") and h == 12:
        return 0
    return h


def parse(text: str, ref: datetime | None = None, lang: str | None = None) -> Parsed:
    """Data/hora de um pedido de alarme ou agendamento (o texto todo, com o comando)."""
    ref = ref or now()
    if mod := i18n.module(lang or i18n.current()):
        return mod.parse_time(text, ref)
    t = _Text(text)
    _consume_command(t)

    if m := t.find(_REL_STRONG):
        secs = _relative_seconds(m.group(0))
        if secs > 0:
            return Parsed(ref + timedelta(seconds=secs), t.leftover(), relative=secs)

    # data
    day: date | None = None
    period = None
    strictly_future_day = False  # "quarta" quando hoje é quarta e a hora já passou -> semana que vem
    if m := t.find(_DATE_REL):
        k = 2 if m.group("dda") else 1 if m.group("tom") else 0
        day, period = ref.date() + timedelta(days=k), m.group("period") or ("manha" if m.group("cedo") else None)
    elif m := t.find(_DATE_WD):
        delta = (_WD_NORM[m.group("wd")] - ref.weekday()) % 7
        if delta == 0 and (m.group("next") or m.group("next2")):
            delta = 7
        day, period = ref.date() + timedelta(days=delta), m.group("period")
        strictly_future_day = delta == 0
    elif (m := t.find(_DATE_DAY)) or (m := t.find(_DATE_DAY_MON)):
        d = 1 if m.group("d") == "primeiro" else int(_num(m.group("d")))
        mon = _MONTH_NORM[m.group("mon")] if m.group("mon") else None
        year = int(m.group("y")) if m.group("y") else None
        try:
            if mon is None:
                day = date(ref.year, ref.month, d)
                if day < ref.date():
                    day = date(ref.year + (ref.month == 12), ref.month % 12 + 1, d)
            else:
                day = date(year or ref.year, mon, d)
                if day < ref.date() and year is None:
                    day = date(ref.year + 1, mon, d)
        except ValueError:
            return Parsed(None, t.leftover())  # "dia 31" num mês de 30 dias

    # hora
    hm: tuple[int, int] | None = None
    tperiod = None
    if m := t.find(_ABS_NOON):
        mins = m.group("m")
        hm = (12 if m.group("noon").startswith("meio") else 0, int(_num(mins) * 60 if mins == "meia" else _num(mins or "0")))
    elif (m := t.find(_ABS_AT)) or (m := t.find(_ABS_H)):
        h = int(_num(m.group("h")))
        mins = m.group("m")
        mi = 30 if mins == "meia" else int(_num(mins)) if mins else 0
        if h <= 24 and mi < 60:
            hm, tperiod = (h % 24, mi), m.group("period")
        else:
            t.used.pop()

    if day is None and hm is None:
        if m := t.find(_REL_WEAK):  # "timer 5 minutos", "alarme de 10 segundos"
            secs = _relative_seconds(m.group(0))
            if secs > 0:
                return Parsed(ref + timedelta(seconds=secs), t.leftover(), relative=secs)
        return Parsed(None, t.leftover())

    label = t.leftover()
    tz = ref.tzinfo
    if hm is None:  # só a data: hora do período ("amanhã de manhã") ou ALARM_DEFAULT_TIME
        if period:
            hm = (_PERIOD_HOUR[period], 0)
        else:
            dh, _, dm = config.ALARM_DEFAULT_TIME.partition(":")
            hm = (int(dh), int(dm or 0))
        return Parsed(datetime.combine(day, datetime.min.time(), tz).replace(hour=hm[0], minute=hm[1]), label,
                      past=day < ref.date())

    h, mi = hm
    p = tperiod or period
    if day is None:
        # só a hora: a próxima vez que ela acontece. Sem "da manhã/tarde", "às 7" pode ser 7h ou 19h.
        options = [_hour(h, p)] if p or not 1 <= h <= 11 else [h, h + 12]
        cands = [datetime.combine(ref.date() + timedelta(days=k), datetime.min.time(), tz).replace(hour=hh, minute=mi)
                 for k in (0, 1) for hh in options]
        return Parsed(min(c for c in cands if c > ref), label)
    when = datetime.combine(day, datetime.min.time(), tz).replace(hour=_hour(h, p), minute=mi)
    if when <= ref and strictly_future_day:
        when += timedelta(days=7)
    return Parsed(when, label, past=when <= ref)


# --- falar ----------------------------------------------------------------------------------
def _clock_words(h: int, m: int) -> tuple[str, bool]:
    """("dez e trinta", plural?) — "meio-dia", "uma e cinco", "vinte e uma horas" ..."""
    if h == 12:
        base, plural = "meio-dia", False
    elif h == 0:
        base, plural = "meia-noite", False
    else:
        base, plural = number_to_words(h, feminine=True), h != 1
    if m:
        return f"{base} e {number_to_words(m)}", plural
    if h in (0, 12):
        return base, plural
    return f"{base} {'horas' if plural else 'hora'}", plural


def say_at(dt: datetime) -> str:
    """ "às dez e trinta", "à uma hora", "ao meio-dia" """
    words, plural = _clock_words(dt.hour, dt.minute)
    article = "ao" if dt.hour == 12 else "às" if plural else "à"
    return f"{article} {words}"


def say_day(dt: datetime, ref: datetime) -> str:
    diff = (dt.date() - ref.date()).days
    if diff == 0:
        return "hoje"
    if diff == 1:
        return "amanhã"
    if diff == 2:
        return "depois de amanhã"
    day = number_to_words(dt.day) if dt.day != 1 else "primeiro"
    if 0 < diff < 7:
        return f"{WEEKDAYS[dt.weekday()]}, dia {day},"
    text = f"dia {day} de {MONTHS[dt.month - 1]}"
    if dt.year != ref.year:
        text += f" de {number_to_words(dt.year)}"
    return text


def say_when(dt: datetime, ref: datetime | None = None, lang: str | None = None) -> str:
    """ "hoje às dez e trinta", "quarta-feira, dia dezesseis, às dez horas" """
    ref = ref or now()
    if mod := i18n.module(lang or i18n.current()):
        return mod.say_when(dt, ref)
    return f"{say_day(dt, ref)} {say_at(dt)}"


def say_duration(seconds: float, lang: str | None = None) -> str:
    """ "dez segundos", "uma hora e trinta minutos", "um dia, duas horas e cinco minutos" """
    if mod := i18n.module(lang or i18n.current()):
        return mod.say_duration(seconds)
    s = int(round(seconds))
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    mi, s = divmod(s, 60)
    parts = []
    for value, one, many, fem in ((d, "dia", "dias", False), (h, "hora", "horas", True),
                                  (mi, "minuto", "minutos", False), (s, "segundo", "segundos", False)):
        if value:
            parts.append(f"{number_to_words(value, feminine=fem)} {one if value == 1 else many}")
    if not parts:
        return "zero segundos"
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " e " + parts[-1]


def say_time(dt: datetime | None = None, lang: str | None = None) -> str:
    """ "São dez e trinta e cinco." / "É uma hora." / "É meio-dia." """
    dt = dt or now()
    if mod := i18n.module(lang or i18n.current()):
        return mod.say_time(dt)
    words, plural = _clock_words(dt.hour, dt.minute)
    return f"{'São' if plural else 'É'} {words}."


def say_date(dt: datetime | None = None, lang: str | None = None) -> str:
    """ "Hoje é domingo, treze de dezembro de dois mil e vinte e seis." """
    dt = dt or now()
    if mod := i18n.module(lang or i18n.current()):
        return mod.say_date(dt)
    day = "primeiro" if dt.day == 1 else number_to_words(dt.day)
    return f"Hoje é {WEEKDAYS[dt.weekday()]}, {day} de {MONTHS[dt.month - 1]} de {number_to_words(dt.year)}."


def context(lang: str | None = None) -> str:
    """Data e hora atuais para o prompt da LLM."""
    dt = now()
    if mod := i18n.module(lang or i18n.current()):
        return mod.context(dt)
    return (f"{WEEKDAYS[dt.weekday()]}, {dt.day} de {MONTHS[dt.month - 1]} de {dt.year}, "
            f"{dt:%H:%M} (fuso {config.TIMEZONE})")

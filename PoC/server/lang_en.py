"""
Inglês: comandos (intents), números por extenso, datas faladas e durações ("in 10 minutes").
Mesma interface de lang_es.py; o português continua em intents.py e timeparse.py.

O parser de datas daqui só entende durações ("alarm in 10 minutes", "timer for half an hour"); datas e
horas absolutas ("tomorrow at 7 am", "next Wednesday at 10") ficam para a LLM (llm.extract_datetime).
Os textos chegam normalizados (intents.normalize): minúsculas, sem acentos e sem pontuação, então
"what's" vira "what s" e "o'clock" vira "o clock".
"""
import re
from datetime import datetime, timedelta

import config
from intents import Intent, IntentData, _original_tail
from timeparse import Parsed, _Text

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]

# --- números --------------------------------------------------------------------------------
_SMALL = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
          "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
NUMBER_WORDS = {w: i for i, w in enumerate(_SMALL)} | {w: i * 10 for i, w in enumerate(_TENS) if w}
_ORDINALS = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh",
             8: "eighth", 9: "ninth", 10: "tenth", 11: "eleventh", 12: "twelfth", 20: "twentieth", 30: "thirtieth"}


def parse_number(text: str) -> int | None:
    """Primeiro número do texto normalizado: "50", "seventy five", "one hundred"."""
    words = text.split()
    for i, w in enumerate(words):
        if w.isdigit():
            return int(w)
        if w == "hundred":  # "a hundred"
            return 100
        if w in NUMBER_WORDS:
            total = NUMBER_WORDS[w]
            nxt = words[i + 1] if i + 1 < len(words) else ""
            if total >= 20 and 0 < NUMBER_WORDS.get(nxt, 0) < 10:
                total += NUMBER_WORDS[nxt]
            elif nxt == "hundred":
                total *= 100
            return total
    return None


def number_to_words(n: int, feminine: bool = False) -> str:  # noqa: ARG001 (mesma interface do espanhol)
    """75 -> "seventy-five", 105 -> "one hundred and five"."""
    n = max(int(n), 0)
    if n < 20:
        return _SMALL[n]
    if n < 100:
        tens, unit = divmod(n, 10)
        return _TENS[tens] + (f"-{_SMALL[unit]}" if unit else "")
    if n < 1000:
        hundreds, rest = divmod(n, 100)
        return f"{_SMALL[hundreds]} hundred" + (f" and {number_to_words(rest)}" if rest else "")
    thousands, rest = divmod(n, 1000)
    words = f"{number_to_words(thousands)} thousand"
    if rest:
        words += f" and {number_to_words(rest)}" if rest < 100 else f" {number_to_words(rest)}"
    return words


def ordinal(n: int) -> str:
    """13 -> "thirteenth", 21 -> "twenty-first" (dias do mês)."""
    if n in _ORDINALS:
        return _ORDINALS[n]
    if n < 20:
        return f"{_SMALL[n]}th"
    tens, unit = divmod(n, 10)
    return f"{_TENS[tens]}-{_ORDINALS[unit]}" if unit else f"{_TENS[tens][:-1]}ieth"


def year_words(y: int) -> str:
    """2026 -> "twenty twenty-six", 2005 -> "two thousand and five"."""
    if 2000 <= y < 2010 or y % 1000 == 0:
        return number_to_words(y)
    hi, lo = divmod(y, 100)
    if lo == 0:
        return f"{number_to_words(hi)} hundred"
    return f"{number_to_words(hi)} {number_to_words(lo) if lo >= 10 else 'oh ' + _SMALL[lo]}"


# --- comandos -------------------------------------------------------------------------------
_PREFIX = re.compile(
    r"^(?:minnie|mini|please|hey|ok|okay|so|and|now|just|can you|could you|would you|will you|"
    r"would you please|can you please|i want you to|i d like you to|i need you to|go ahead and)\s+"
)
_SUFFIX = re.compile(r"\s+(?:please|minnie|mini|now|for me|thanks|thank you|ok|okay)$")


def strip_polite(norm: str) -> str:
    while m := _PREFIX.match(norm):
        norm = norm[m.end():]
    while m := _SUFFIX.search(norm):
        norm = norm[:m.start()]
    return norm


# horas, data e alarmes (mesmos parâmetros do português: ver intents.parse_clock)
_C_TIME = re.compile(
    r"\bwhat(?: s| is)? the time\b|\bwhat time (?:is it|it is)\b|^what time$"
    r"|\b(?:tell|give) me the time\b|^(?:the\s+)?(?:current\s+)?time$"
    r"|\bdo you (?:know|have) (?:the|what) time\b"
)
_C_DATE = re.compile(
    r"\bwhat(?: s| is)? (?:the |today s )?date\b|\bwhat day (?:is it|is today|it is)\b|^what(?: s| is)? today$"
    r"|\btoday s date\b|\bwhich day is (?:it|today)\b|^(?:the\s+)?date$"
)
_C_NOUN = r"(?:alarms?|reminders?|timers?|appointments?|events?|schedule|agenda)"
_C_LIST = re.compile(
    rf"^(?:what|which)(?: s| are| is)?\s+(?:my\s+|the\s+)?(?:upcoming\s+|next\s+)?{_C_NOUN}\b"
    rf"|^(?:do i have|are there|is there|have i got|have i set)\s+(?:any\s+)?(?:upcoming\s+)?{_C_NOUN}"
    rf"|^(?:list|show|tell|read|give)\s+(?:me\s+)?(?:all\s+)?(?:of\s+)?(?:my\s+|the\s+)?{_C_NOUN}"
)
_C_CANCEL = re.compile(
    r"^(?:cancel|delete|remove|clear|disable|erase|turn off|switch off|stop)\s+"
    r"(?P<all>(?:all|every)\s+(?:of\s+)?)?(?:(?:the|my|that|this)\s+)*"
    rf"(?P<which>next\s+|last\s+|latest\s+)?(?P<noun>{_C_NOUN})\b"
)
_C_SET = re.compile(
    r"^(?:(?:set|create|make|add|start|put|schedule|i want|i need|i d like|give me)\s+"
    r"(?:(?:me|up|an|a|new|the|my|another)\s+)*)?(?P<alarm>alarm|timer|reminder|countdown)\b"
    r"|^(?P<schedule>schedule|book)\b"
    r"|^(?P<wake>wake me(?:\s+up)?|wake up)\b"
    r"|^(?P<remind>remind me|alert me|let me know|notify me)(?:\s+(?P<de>to|about|of|that))?\b"
)


def parse_clock(t: str) -> tuple | None:
    if _C_TIME.search(t):
        return Intent.TIME, "time"
    if _C_DATE.search(t):
        return Intent.TIME, "date"
    if _C_LIST.match(t):
        return Intent.ALARM_LIST, ""
    if m := _C_CANCEL.match(t):
        plural = m.group("noun").endswith("s") or m.group("noun") in ("schedule", "agenda")
        which = "all" if m.group("all") or plural else "last" if (m.group("which") or "").strip() in (
            "last", "latest") else "next"
        return Intent.ALARM_CANCEL, which
    if m := _C_SET.match(t):
        if m.group("alarm") or m.group("wake"):
            return Intent.ALARM, "alarm"
        if m.group("schedule"):
            return Intent.ALARM, "schedule"
        return Intent.ALARM, "remind" if m.group("de") else "maybe"
    return None


# volume (mesmos parâmetros do português: ver intents.parse_volume)
_V_QUERY = re.compile(r"^(?:what|how loud)\b.*\bvolume\b|^how loud (?:are you|is it)\b")
_V_UNMUTE = re.compile(
    r"^(?:unmute(?: yourself| the sound| the volume)?|sound on|turn (?:the )?(?:sound|volume|audio) (?:back )?on"
    r"|turn on (?:the )?(?:sound|volume|audio)|bring (?:back )?(?:the )?(?:sound|volume)(?: back)?"
    r"|you can (?:talk|speak) again)$"
)
_V_MUTE = re.compile(
    r"^(?:mute(?: yourself| the sound| the volume| the audio)?|be quiet|go quiet|stay quiet|keep quiet"
    r"|go silent|silence|silent mode|hush|shush|turn (?:the )?(?:sound|volume|audio) off"
    r"|turn off (?:the )?(?:sound|volume|audio))$"
)
_V_LOUDER = re.compile(
    r"^(?:(?:speak|talk|play|sing|be|make it|go)\s+)?(?:(?:a little|a bit|a little bit|a lot|much|way)\s+)?"
    r"(louder|quieter|softer)$"
)
_V_VERBS = r"turn|set|change|put|make|adjust|bring|move|lower|decrease|reduce|drop|raise|increase|boost|pump|crank"
_V_DOWN_VERBS = {"lower", "decrease", "reduce", "drop"}
_V_UP_VERBS = {"raise", "increase", "boost", "pump", "crank"}
_V_MAIN = re.compile(
    rf"^(?:(?P<verb>{_V_VERBS})(?:\s+(?P<part>up|down))?\s+)?(?:(?:it|the|my|your|this|that)\s+)?"
    r"(?P<obj>volume|sound|audio|music)\b(?P<rest>.*)$"
)
_V_ADV = r"up|down|louder|quieter|softer|a|little|bit|lot|some|more|way|all the way"
_V_BARE = re.compile(  # sem objeto: "turn it up", "turn it down a bit", "lower it to thirty"
    rf"^(?P<verb>{_V_VERBS})(?:\s+it)?(?P<rest>(?:\s+(?:{_V_ADV}))*)(?:\s+(?:to|at)\s+(?P<value>.+))?$"
)


def _volume_value(rest: str, down: bool) -> str | None:
    if re.search(r"\b(?:max|maximum|full|all the way up)\b", rest):
        return "100"
    if re.search(r"\b(?:min|minimum|all the way down)\b", rest):
        return str(config.VOLUME_MIN_LEVEL)
    if re.search(r"\b(?:mute|silent)\b", rest):
        return "0"
    n = parse_number(rest)
    if n is not None:
        return str(max(0, min(100, n)))
    return None


def _direction(verb: str | None, words: str) -> str | None:
    if verb in _V_DOWN_VERBS or re.search(r"\b(?:down|quieter|softer|lower)\b", words):
        return "-"
    if verb in _V_UP_VERBS or re.search(r"\b(?:up|louder|higher)\b", words):
        return "+"
    return None


def parse_volume(t: str) -> str | None:
    if _V_QUERY.match(t):
        return "?"
    if _V_UNMUTE.match(t):
        return "unmute"
    if _V_MUTE.match(t):
        return "0"
    if m := _V_LOUDER.match(t):
        return "+" if m.group(1) == "louder" else "-"
    if m := _V_MAIN.match(t):
        verb, rest = m.group("verb"), m.group("rest")
        direction = _direction(verb, f"{m.group('part') or ''} {rest}")
        value = _volume_value(rest, direction == "-")
        if m.group("obj") != "volume" and direction is None:
            return value  # "sound"/"music" só com valor: "put the music of Queen" é música
        if value is not None:
            return value
        if direction:
            return direction
        if re.search(r"\btoo (?:loud|high)\b", rest):
            return "-"
        if re.search(r"\btoo (?:low|quiet|soft)\b", rest):
            return "+"
        return "" if (verb or not rest.strip()) else None
    if m := _V_BARE.match(t):
        direction = _direction(m.group("verb"), m.group("rest"))
        if m.group("value"):
            return _volume_value(m.group("value"), direction == "-")
        return direction
    return None


# música, parar e pesquisa (grupo 2 = parâmetro, como no português)
_PLAY_VERBS = r"play|put on|i want to hear|i want to listen to|let me hear|i d like to hear|i d like to listen to"
_PLAY_OBJ = r"(?:\s+(?:the|a|some)?\s*(?:song|music|track|tune))?(?:\s+(?:by|from|of|for me))?"
_DICTIONARY = {
    Intent.PLAY: re.compile(rf"^((?:{_PLAY_VERBS}){_PLAY_OBJ})\b(.*)"),
    Intent.STOP: re.compile(
        r"^(?:stop|pause|enough|that s enough|turn it off|turn that off|shut it off|cancel)"
        r"(?:\s+(?:the\s+|this\s+|that\s+)?(?:music|song|sound|it|this|that|alarm|playing|playback))?"
        r"(?:\s+(?:please|minnie|mini|now))?$"
    ),
    Intent.SEARCH: re.compile(r"^(search for|search|look up|google)\b(.*)"),
    Intent.YES: re.compile(r"^(yes|yeah|yep|sure|of course|ok|okay)\b"),
    Intent.NO: re.compile(r"^(no|nope|nah|never)\b"),
}


def _strip_prefix(norm: str) -> str:
    while m := _PREFIX.match(norm):
        norm = norm[m.end():]
    return norm


def get_intent(norm: str, utterance: str) -> IntentData:
    t = strip_polite(norm)
    if clock := parse_clock(t):
        return IntentData(clock[0], utterance, [clock[1]])
    if (volume := parse_volume(t)) is not None:
        return IntentData(Intent.VOLUME, utterance, [volume])
    head = _strip_prefix(norm)  # sem tirar o fim: o parâmetro da música é o fim do texto original
    for intent, regex in _DICTIONARY.items():
        if m := regex.match(head):
            params = []
            if intent == Intent.SEARCH:
                params = [m.group(2).strip()]
            elif intent == Intent.PLAY:
                params = [_original_tail(utterance, m.group(2))]
            return IntentData(intent, utterance, params)
    return IntentData(Intent.UNRECOGNIZED, utterance)


# --- durações ("in 10 minutes") -------------------------------------------------------------
_N = (rf"(?:\d+|(?:{'|'.join(w for w in _TENS if w)})(?:\s+(?:{'|'.join(_SMALL[1:10])}))?\b"
      rf"|(?:{'|'.join(sorted(_SMALL, key=len, reverse=True))})\b|an|a)")
_UNIT = r"(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|h|days?|weeks?)"
_PART = rf"(?:(?:{_N}|half an?|half a)\s+{_UNIT}(?:\s+and\s+a\s+half)?)"
_PART_G = re.compile(rf"(?P<n>{_N}|half an?|half a)\s+(?P<u>{_UNIT})(?P<half>\s+and\s+a\s+half)?")
_REL_STRONG = re.compile(
    rf"\b(?:in|after|within)\s+(?:(?:another|about|around|like|just)\s+)?{_PART}(?:\s+(?:and\s+)?{_PART})*\b"
)
_REL_WEAK = re.compile(rf"\b(?:(?:for|of)\s+)?{_PART}(?:\s+(?:and\s+)?{_PART})*\b")
_UNIT_S = {"sec": 1, "min": 60, "h": 3600, "hr": 3600, "hou": 3600, "day": 86400, "wee": 604800}
# sobrou data/hora absoluta ("in 2 days at 10 am"): a LLM resolve
_ABSOLUTE = re.compile(
    r"\b(?:at|am|pm|today|tonight|tomorrow|noon|midnight|morning|afternoon|evening|o clock|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|\d+)\b"
)
_EDGE = {"to", "for", "in", "at", "me", "a", "an", "the", "that", "about", "of", "please", "and", "minnie", "mini",
         "on", "my"}


def _seconds(span: str) -> float:
    total = 0.0
    for m in _PART_G.finditer(span):
        n = m.group("n")
        value = 0.5 if n.startswith("half") else 1 if n in ("a", "an") else parse_number(n) or 0
        unit = m.group("u")
        secs = _UNIT_S.get(unit[:3], _UNIT_S.get(unit[:2], _UNIT_S.get(unit[:1], 0)))
        total += (value + (0.5 if m.group("half") else 0)) * secs
    return total


def parse_time(text: str, ref: datetime) -> Parsed:
    t = _Text(text, _EDGE, _EDGE)
    pos = 0
    while m := _PREFIX.match(t.norm[pos:]):
        pos += m.end()
    if m := _C_SET.match(t.norm[pos:]):
        pos += m.end()
    if pos:
        t.used.append((0, pos))
    if m := _SUFFIX.search(t.norm):
        t.used.append((m.start(), len(t.norm)))
    m = t.find(_REL_STRONG) or t.find(_REL_WEAK)
    if m and (secs := _seconds(m.group(0))) > 0:
        label = t.leftover()
        if not _ABSOLUTE.search(label.lower()):
            return Parsed(ref + timedelta(seconds=secs), label, relative=secs)
    return Parsed(None, t.leftover())


# --- falar ----------------------------------------------------------------------------------
def _period(h: int) -> str:
    if 5 <= h < 12:
        return "in the morning"
    if 12 <= h < 18:
        return "in the afternoon"
    if 18 <= h < 22:
        return "in the evening"
    return "at night"


def _clock(dt: datetime) -> str:
    """ "ten thirty-five in the morning", "noon", "seven o'clock in the evening" """
    h, m = dt.hour, dt.minute
    if m == 0 and h in (0, 12):
        return "noon" if h == 12 else "midnight"
    mins = " o'clock" if m == 0 else f" oh {_SMALL[m]}" if m < 10 else f" {number_to_words(m)}"
    return f"{number_to_words(h % 12 or 12)}{mins} {_period(h)}"


def say_day(dt: datetime, ref: datetime) -> str:
    diff = (dt.date() - ref.date()).days
    if diff == 0:
        return "today"
    if diff == 1:
        return "tomorrow"
    if diff == 2:
        return "the day after tomorrow"
    if 0 < diff < 7:
        return f"on {WEEKDAYS[dt.weekday()]}, the {ordinal(dt.day)},"
    text = f"on {MONTHS[dt.month - 1]} {ordinal(dt.day)}"
    if dt.year != ref.year:
        text += f", {year_words(dt.year)},"
    return text


def say_when(dt: datetime, ref: datetime) -> str:
    """ "today at ten thirty in the morning", "on Wednesday, the sixteenth, at ten o'clock in the morning" """
    return f"{say_day(dt, ref)} at {_clock(dt)}"


def say_duration(seconds: float) -> str:
    """ "ten seconds", "one hour and thirty minutes" """
    s = int(round(seconds))
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    mi, s = divmod(s, 60)
    parts = [f"{number_to_words(v)} {one if v == 1 else one + 's'}"
             for v, one in ((d, "day"), (h, "hour"), (mi, "minute"), (s, "second")) if v]
    if not parts:
        return "zero seconds"
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def say_time(dt: datetime) -> str:
    """ "It's ten thirty-five in the morning." """
    return f"It's {_clock(dt)}."


def say_date(dt: datetime) -> str:
    """ "Today is Sunday, December thirteenth, twenty twenty-six." """
    return f"Today is {WEEKDAYS[dt.weekday()]}, {MONTHS[dt.month - 1]} {ordinal(dt.day)}, {year_words(dt.year)}."


def context(dt: datetime) -> str:
    """Data e hora atuais para o prompt da LLM."""
    return (f"{WEEKDAYS[dt.weekday()]}, {MONTHS[dt.month - 1]} {dt.day}, {dt.year}, {dt:%H:%M} "
            f"(time zone {config.TIMEZONE})")

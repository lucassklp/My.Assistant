"""
Espanhol: comandos (intents), números por extenso, datas faladas e durações ("en 10 minutos").
Mesma interface de lang_en.py; o português continua em intents.py e timeparse.py.

O parser de datas daqui só entende durações ("alarma en 10 minutos", "temporizador de media hora");
datas e horas absolutas ("mañana a las 7", "el miércoles a las 10") ficam para a LLM (llm.extract_datetime).
Os textos chegam normalizados (intents.normalize): minúsculas, sem acentos e sem pontuação.
"""
import re
from datetime import datetime, timedelta

import config
from intents import Intent, IntentData, _original_tail, normalize
from timeparse import Parsed, _Text

WEEKDAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
          "noviembre", "diciembre"]

# --- números --------------------------------------------------------------------------------
_UNITS = [
    "cero", "uno", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve", "diez", "once", "doce",
    "trece", "catorce", "quince", "dieciséis", "diecisiete", "dieciocho", "diecinueve", "veinte", "veintiuno",
    "veintidós", "veintitrés", "veinticuatro", "veinticinco", "veintiséis", "veintisiete", "veintiocho",
    "veintinueve",
]
_TENS = ["", "", "veinte", "treinta", "cuarenta", "cincuenta", "sesenta", "setenta", "ochenta", "noventa"]
_HUNDREDS = ["", "ciento", "doscientos", "trescientos", "cuatrocientos", "quinientos", "seiscientos",
             "setecientos", "ochocientos", "novecientos"]
NUMBER_WORDS = (
    {normalize(w): i for i, w in enumerate(_UNITS)}
    | {w: i * 10 for i, w in enumerate(_TENS) if w}
    | {"un": 1, "una": 1, "veintiun": 21, "veintiuna": 21, "cien": 100, "ciento": 100}
)


def parse_number(text: str) -> int | None:
    """Primeiro número do texto normalizado: "50", "setenta y cinco", "veintidos"."""
    words = re.sub(r"\bun (?:poco|poquito)\b", " ", text).split()
    for i, w in enumerate(words):
        if w.isdigit():
            return int(w)
        if w in NUMBER_WORDS:
            total = NUMBER_WORDS[w]
            if (30 <= total < 100 and i + 2 < len(words) and words[i + 1] == "y"
                    and 0 < NUMBER_WORDS.get(words[i + 2], 0) < 10):
                total += NUMBER_WORDS[words[i + 2]]
            return total
    return None


def number_to_words(n: int, feminine: bool = False) -> str:
    """75 -> "setenta y cinco", 2026 -> "dos mil veintiséis"; feminine: "una"/"veintiuna" no fim (horas)."""
    n = max(int(n), 0)
    if n < 30:
        words = _UNITS[n]
    elif n < 100:
        tens, unit = divmod(n, 10)
        words = _TENS[tens] + (f" y {_UNITS[unit]}" if unit else "")
    elif n == 100:
        words = "cien"
    elif n < 1000:
        hundreds, rest = divmod(n, 100)
        words = _HUNDREDS[hundreds] + (f" {number_to_words(rest)}" if rest else "")
    else:
        thousands, rest = divmod(n, 1000)
        words = "mil" if thousands == 1 else f"{_apocope(number_to_words(thousands))} mil"
        if rest:
            words += f" {number_to_words(rest)}"
    if feminine:
        words = re.sub(r"uno$", "una", words)
    return words


def _apocope(words: str) -> str:
    """Antes de substantivo masculino: "uno" -> "un", "veintiuno" -> "veintiún" ("un minuto", "veintiún días")."""
    return re.sub(r"veintiuno$", "veintiún", re.sub(r"\buno$", "un", words))


# --- comandos -------------------------------------------------------------------------------
_PREFIX = re.compile(
    r"^(?:minnie|mini|por favor|oye|tu|entonces|y|ahora|vale|puedes|podrias|me puedes|me podrias|"
    r"quiero que|quisiera que|necesito que)\s+"
)
_SUFFIX = re.compile(r"\s+(?:por favor|minnie|mini|ahora|ya|vale|gracias)$")


def strip_polite(norm: str) -> str:
    while m := _PREFIX.match(norm):
        norm = norm[m.end():]
    while m := _SUFFIX.search(norm):
        norm = norm[:m.start()]
    return norm


# horas, data e alarmes (mesmos parâmetros do português: ver intents.parse_clock)
_C_TIME = re.compile(
    r"\bque horas?\s+(?:es|son|tienes|sera)\b|^(?:me\s+)?(?:dices|dime|di|decir|decirme)\s+(?:la|que)\s+hora\b"
    r"|^(?:la\s+)?hora(?:\s+actual)?$|\bsabes (?:que hora|la hora)\b|\btienes (?:la )?hora\b"
)
_C_DATE = re.compile(
    r"\bque (?:dia|fecha) es hoy\b|\ba que (?:dia|fecha) estamos\b|^que dia es$|\bcual es la fecha\b"
    r"|\bhoy que dia es\b|^(?:me\s+)?(?:dices|dime|di)\s+la fecha\b|\ben que dia estamos\b"
    r"|^(?:la\s+)?fecha(?:\s+de\s+hoy)?$"
)
_C_NOUN = (
    r"(?:alarmas?|despertador(?:es)?|recordatorios?|temporizador(?:es)?|cronometros?|citas?|eventos?|agenda)"
)
_C_LIST = re.compile(
    rf"^(?:cuales|cual|que)\s+(?:son\s+|es\s+)?(?:los\s+|las\s+|el\s+|la\s+)?(?:mis\s+|mi\s+)?"
    rf"(?:proxim[oa]s?\s+)?{_C_NOUN}\b"
    rf"|^(?:yo\s+)?(?:tengo|hay)\s+(?:algun\s+|alguna\s+|algunos\s+|algunas\s+)?{_C_NOUN}"
    rf"|^(?:me\s+)?(?:lista|listar|enumera|muestra|muestrame|dime|di|lee|leeme)\s+(?:todos\s+|todas\s+)?"
    rf"(?:los\s+|las\s+|el\s+|la\s+)?(?:mis\s+|mi\s+)?{_C_NOUN}"
)
_C_CANCEL = re.compile(
    r"^(?:cancela|cancelar|cancele|borra|borrar|borre|elimina|eliminar|elimine|quita|quitar|quite|"
    r"desactiva|desactivar|desactive|apaga|apagar|apague|anula|anular|anule)\s+"
    r"(?P<all>(?:todos\s+los|todas\s+las|todo)\s+)?(?:(?:los|las|el|la|mi|mis)\s+)*"
    rf"(?P<which>proxim[oa]\s+|ultim[oa]\s+)?(?P<noun>{_C_NOUN})\b"
)
_C_SET = re.compile(
    r"^(?:(?:me\s+)?(?:pon|ponme|poner|ponerme|pone|ponga|crea|crear|cree|programa|programar|programe|"
    r"activa|activar|configura|configurar|anade|anadir|agrega|agregar|quiero|quisiera|necesito)\s+"
    r"(?:(?:un|una|el|la|nuevo|nueva|otra|otro)\s+)*)?"
    r"(?P<alarm>alarma|despertador|recordatorio|temporizador|cronometro)\b"
    r"|^(?P<schedule>agenda|agendar|agende|anota|anotar|apunta|apuntar)\b"
    r"|^(?:me\s+)?(?P<wake>despiertame|despierta|despertarme|despertar)(?:\s+me)?\b"
    r"|^(?:me\s+)?(?P<remind>recuerdame|recordarme|recuerda|recordar|avisame|avisa|avisarme)(?:\s+me)?"
    r"(?:\s+(?P<de>de|que|para))?\b"
)


def parse_clock(t: str) -> tuple | None:
    if _C_TIME.search(t):
        return Intent.TIME, "time"
    if _C_DATE.search(t):
        return Intent.TIME, "date"
    if _C_LIST.match(t):
        return Intent.ALARM_LIST, ""
    if m := _C_CANCEL.match(t):
        plural = m.group("noun").endswith("s") or m.group("noun") == "agenda"
        last = (m.group("which") or "").startswith("ultim")
        which = "all" if m.group("all") or plural else "last" if last else "next"
        return Intent.ALARM_CANCEL, which
    if m := _C_SET.match(t):
        if m.group("alarm") or m.group("wake"):
            return Intent.ALARM, "alarm"
        if m.group("schedule"):
            return Intent.ALARM, "schedule"
        return Intent.ALARM, "remind" if m.group("de") else "maybe"
    return None


# volume (mesmos parâmetros do português: ver intents.parse_volume)
_V_DOWN = r"baja|bajar|baje|bajale|bajalo|disminuye|disminuir|disminuya|reduce|reducir|reduzca"
_V_UP = r"sube|subir|suba|subele|subelo|aumenta|aumentar|aumente|eleva|elevar|eleve"
_V_SET = (
    r"cambia|cambiar|cambie|pon|poner|ponga|deja|dejar|deje|ajusta|ajustar|ajuste|configura|configurar|"
    r"establece|establecer|regula|regular|quiero|quisiera"
)
_V_ADV = r"un poco|un poquito|solo un poco|mas|bastante|mucho|todo|otra vez|un poco mas"
_V_QUERY = re.compile(
    r"^(?:cual|cuanto|como|en cuanto|a cuanto|que)\b.*\b(?:volumen|sonido)\b|^(?:el\s+)?volumen\s+esta\s+en\s+cuanto"
)
_V_UNMUTE = re.compile(
    r"^(?:(?:quita|quitar|quite|saca|sacar|desactiva|desactivar)\s+(?:el\s+)?(?:silencio|mute|modo silencio)"
    r"|desmutea|desmutear"
    r"|(?:vuelve|volver|devuelve|devuelveme|enciende|encender|activa|activar)\s+(?:el\s+)?(?:sonido|volumen|audio)$"
    r"|(?:vuelve|volver)\s+a\s+hablar)\b"
)
_V_MUTE = re.compile(
    r"^(?:(?:quedate|queda|quedarte|estate)\s+(?:callada|callado|calladita|en silencio|muda|mudo)"
    r"|(?:silencia|silenciar|silencie|mutea|mutear|mutee)"
    r"|(?:quita|quitar|quite)\s+(?:el\s+|todo el\s+)?(?:sonido|volumen|audio)"
    r"|(?:pon|poner|ponte|activa|activar|entra en)\s+(?:el\s+|en\s+)?(?:modo\s+)?(?:silencio|silencioso|mute)"
    r"|silencio|modo\s+(?:silencio|silencioso))\b"
)
_V_LOUDER = re.compile(
    r"^(?:(?:habla|hable|hablame|ponlo|ponla|canta|toca)\s+)?(?:un poco\s+|un poquito\s+)?"
    r"mas\s+(alto|fuerte|bajo|bajito|despacio)$"
)
_V_MAIN = re.compile(
    rf"^(?:(?:(?P<down>{_V_DOWN})|(?P<up>{_V_UP})|(?P<set>{_V_SET}))(?:\s+(?:{_V_ADV}))*\s+)?"
    r"(?:(?:el|la|ese|esa|este|esta)\s+)?(?P<obj>volumen|sonido|musica|audio)\b(?P<rest>.*)$"
)
_V_BARE = re.compile(  # sem objeto: "baja un poco", "sube a treinta", "subele"
    rf"^(?:(?P<down>{_V_DOWN})|(?P<up>{_V_UP}))(?P<adv>(?:\s+(?:{_V_ADV}))*)"
    r"(?:\s+(?:(?:a|al|hasta|en|para)\s+)?(?P<rest>.+))?$"
)


def _volume_value(rest: str, down: bool) -> str | None:
    if re.search(r"\b(?:maximo|maxima|tope)\b", rest):
        return "100"
    if not down and re.search(r"\btodo\b", rest):
        return "100"
    if re.search(r"\b(?:minimo|minima)\b", rest):
        return str(config.VOLUME_MIN_LEVEL)
    if re.search(r"\b(?:silencio|mute)\b", rest):
        return "0"
    n = parse_number(rest)
    if n is not None:
        return str(max(0, min(100, n)))
    if re.search(r"\bmas (?:alto|fuerte)\b", rest):
        return "+"
    if re.search(r"\bmas (?:bajo|bajito)\b", rest):
        return "-"
    return None


def parse_volume(t: str) -> str | None:
    if _V_QUERY.match(t):
        return "?"
    if _V_UNMUTE.match(t):
        return "unmute"
    if _V_MUTE.match(t):
        return "0"
    if m := _V_LOUDER.match(t):
        return "+" if m.group(1) in ("alto", "fuerte") else "-"
    if m := _V_MAIN.match(t):
        down, up, rest = bool(m.group("down")), bool(m.group("up")), m.group("rest")
        value = _volume_value(rest, down)
        if m.group("obj") != "volumen" and not (down or up):
            return value  # "sonido"/"música" só com valor: "pon la música de Shakira" é música
        if value is not None:
            return value
        if down or up:
            return "-" if down else "+"
        if re.search(r"\b(?:muy|demasiado|esta)\s+alto\b", rest):
            return "-"
        if re.search(r"\b(?:muy|demasiado|esta)\s+bajo\b", rest):
            return "+"
        return "" if (m.group("set") or not rest.strip()) else None
    if m := _V_BARE.match(t):
        if m.group("rest"):
            return _volume_value(m.group("rest"), bool(m.group("down")))
        return "-" if m.group("down") else "+"
    return None


# música, parar e pesquisa (grupo 2 = parâmetro, como no português)
_PLAY_VERBS = r"pon|ponme|poner|pone|toca|tocar|reproduce|reproducir|quiero escuchar|quiero oir|me pones|play"
_PLAY_OBJ = r"(?:\s+(?:la|una|el|un|algo de)?\s*(?:cancion|musica|tema))?(?:\s+(?:de|del|para mi))?"
_DICTIONARY = {
    Intent.PLAY: re.compile(rf"^((?:{_PLAY_VERBS}){_PLAY_OBJ})\b(.*)"),
    Intent.STOP: re.compile(
        r"^(?:para|pare|parar|detente|deten|basta|apaga|apagalo|stop|cancela|cancelar|pausa|pausar)"
        r"(?:\s+(?:la\s+|el\s+|eso\s+|esto\s+)?(?:musica|cancion|sonido|eso|esto|alarma|despertador))?"
        r"(?:\s+(?:por favor|minnie|mini|ya))?$"
    ),
    Intent.SEARCH: re.compile(r"^(busca sobre|busca|buscar|investiga sobre|investiga)\b(.*)"),
    Intent.YES: re.compile(r"^(si|claro|por supuesto|vale|de acuerdo|ok)\b"),
    Intent.NO: re.compile(r"^(no|para nada|nunca|de ninguna manera)\b"),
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


# --- durações ("en 10 minutos") -------------------------------------------------------------
_N = (rf"(?:\d+|(?:{'|'.join(_TENS[3:])})(?:\s+y\s+(?:uno|una|un|dos|tres|cuatro|cinco|seis|siete|ocho|nueve))?\b"
      rf"|(?:{'|'.join(sorted(NUMBER_WORDS, key=len, reverse=True))})\b)")
_UNIT = r"(?:segundos?|seg|minutos?|min|mins|horas?|hrs?|h|dias?|semanas?)"
_PART = rf"(?:(?:{_N}|media|medio)\s+{_UNIT}(?:\s+y\s+(?:media|medio))?)"
_PART_G = re.compile(rf"(?P<n>{_N}|media|medio)\s+(?P<u>{_UNIT})(?P<half>\s+y\s+(?:media|medio))?")
_REL_STRONG = re.compile(
    rf"\b(?:en|dentro\s+de|despues\s+de|tras|de\s+aqui\s+a)\s+(?:(?:unos|unas|otros|otras)\s+)?{_PART}"
    rf"(?:\s+(?:y\s+)?{_PART})*\b"
)
_REL_WEAK = re.compile(rf"\b(?:(?:de|por|durante|para)\s+)?{_PART}(?:\s+(?:y\s+)?{_PART})*\b")
_UNIT_S = {"seg": 1, "min": 60, "h": 3600, "hr": 3600, "hor": 3600, "dia": 86400, "sem": 604800}
# sobrou data/hora absoluta ("en dos días a las 10"): a LLM resolve
_ABSOLUTE = re.compile(
    r"\b(?:a las|a la|hoy|manana|pasado|mediodia|medianoche|tarde|noche|madrugada|que viene|"
    r"lunes|martes|miercoles|jueves|viernes|sabado|domingo|\d+)\b"
)
_EDGE = {"para", "de", "del", "que", "en", "a", "al", "el", "la", "los", "las", "y", "me", "por", "favor",
         "minnie", "mini", "un", "una", "lo", "sobre"}


def _seconds(span: str) -> float:
    total = 0.0
    for m in _PART_G.finditer(span):
        n = m.group("n")
        value = 0.5 if n in ("media", "medio") else parse_number(n) or 0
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
        if not _ABSOLUTE.search(normalize(label)):
            return Parsed(ref + timedelta(seconds=secs), label, relative=secs)
    return Parsed(None, t.leftover())


# --- falar ----------------------------------------------------------------------------------
def _period(h: int) -> str:
    if 1 <= h < 6:
        return "de la madrugada"
    if 6 <= h < 12:
        return "de la mañana"
    if 12 <= h < 20:
        return "de la tarde"
    return "de la noche"


def _clock(dt: datetime) -> tuple[str, str]:
    """(artigo, hora): ("las", "diez y media de la mañana"), ("la", "una y cinco de la tarde"), ("el", "mediodía")."""
    h, m = dt.hour, dt.minute
    if m == 0 and h in (0, 12):
        return "", "mediodía" if h == 12 else "medianoche"
    h12 = h % 12 or 12
    mins = "en punto" if m == 0 else "y cuarto" if m == 15 else "y media" if m == 30 else f"y {number_to_words(m)}"
    return ("la" if h12 == 1 else "las"), f"{number_to_words(h12, feminine=True)} {mins} {_period(h)}"


def say_at(dt: datetime) -> str:
    """ "a las diez y media de la mañana", "a la una en punto de la tarde", "al mediodía", "a medianoche" """
    article, words = _clock(dt)
    if not article:
        return "al mediodía" if words == "mediodía" else "a medianoche"
    return f"a {article} {words}"


def say_day(dt: datetime, ref: datetime) -> str:
    diff = (dt.date() - ref.date()).days
    if diff == 0:
        return "hoy"
    if diff == 1:
        return "mañana"
    if diff == 2:
        return "pasado mañana"
    day = "primero" if dt.day == 1 else number_to_words(dt.day)
    if 0 < diff < 7:
        return f"el {WEEKDAYS[dt.weekday()]}, día {day},"
    text = f"el {day} de {MONTHS[dt.month - 1]}"
    if dt.year != ref.year:
        text += f" de {number_to_words(dt.year)}"
    return text


def say_when(dt: datetime, ref: datetime) -> str:
    """ "hoy a las diez y media de la mañana", "el miércoles, día dieciséis, a las diez en punto de la mañana" """
    return f"{say_day(dt, ref)} {say_at(dt)}"


def say_duration(seconds: float) -> str:
    """ "diez segundos", "una hora y treinta minutos", "un minuto" """
    s = int(round(seconds))
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    mi, s = divmod(s, 60)
    parts = []
    for value, one, many, fem in ((d, "día", "días", False), (h, "hora", "horas", True),
                                  (mi, "minuto", "minutos", False), (s, "segundo", "segundos", False)):
        if value:
            words = number_to_words(value, feminine=True) if fem else _apocope(number_to_words(value))
            parts.append(f"{words} {one if value == 1 else many}")
    if not parts:
        return "cero segundos"
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " y " + parts[-1]


def say_time(dt: datetime) -> str:
    """ "Son las diez y media de la mañana." / "Es la una y cinco de la tarde." / "Es mediodía." """
    article, words = _clock(dt)
    if not article:
        return f"Es {words}."
    return f"{'Es' if article == 'la' else 'Son'} {article} {words}."


def say_date(dt: datetime) -> str:
    """ "Hoy es domingo, trece de diciembre de dos mil veintiséis." """
    day = "primero" if dt.day == 1 else number_to_words(dt.day)
    return f"Hoy es {WEEKDAYS[dt.weekday()]}, {day} de {MONTHS[dt.month - 1]} de {number_to_words(dt.year)}."


def context(dt: datetime) -> str:
    """Data e hora atuais para o prompt da LLM."""
    return (f"{WEEKDAYS[dt.weekday()]}, {dt.day} de {MONTHS[dt.month - 1]} de {dt.year}, {dt:%H:%M} "
            f"(zona horaria {config.TIMEZONE})")

"""API REST do PWA (web/): idioma, alarmes, push notification e a CA local para instalar no celular."""
import os
from datetime import datetime

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

import alarms
import config
import i18n
import timeparse
from push import service as push

router = APIRouter()


def alarm_json(alarm: alarms.Alarm, ref: datetime | None = None) -> dict:
    at = datetime.fromtimestamp(alarm.at, timeparse.TZ)
    return {
        "id": alarm.id,
        "at": at.isoformat(timespec="seconds"),
        "label": alarm.label,
        "spoken": timeparse.say_when(at, ref or timeparse.now()),
    }


def alarms_json() -> list[dict]:
    ref = timeparse.now()
    return [alarm_json(a, ref) for a in alarms.store.pending()]


@router.get("/api/info")
async def info():
    return {
        "timezone": config.TIMEZONE,
        "push_key": push.public_key,
        "https_port": config.HTTPS_PORT,
        "language": i18n.current(),
        "languages": [{"code": x.code, "name": x.name, "locale": x.locale} for x in i18n.LANGUAGES.values()],
    }


class LanguageChoice(BaseModel):
    language: str  # "pt" | "en" | "es"


@router.post("/api/language")
async def set_language(body: LanguageChoice):
    """Seletor do PWA: muda o idioma de todos (os clientes recebem {"type": "language"} pelo /ws)."""
    try:
        i18n.set_language(body.language)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"language": i18n.current()}


@router.get("/api/alarms")
async def list_alarms():
    return alarms_json()


class NewAlarm(BaseModel):
    when: str  # "AAAA-MM-DDTHH:MM[:SS]", horário local no TIMEZONE do servidor
    label: str = ""


@router.post("/api/alarms", status_code=201)
async def create_alarm(body: NewAlarm):
    try:
        when = datetime.fromisoformat(body.when)
    except ValueError:
        raise HTTPException(400, i18n.t("API_INVALID_DATE"))
    when = when.replace(tzinfo=timeparse.TZ) if when.tzinfo is None else when.astimezone(timeparse.TZ)
    if when <= timeparse.now():
        raise HTTPException(400, i18n.t("API_PAST_DATE"))
    return alarm_json(alarms.store.add(when.timestamp(), body.label.strip()))


@router.delete("/api/alarms/{alarm_id}")
async def delete_alarm(alarm_id: str):
    alarm = alarms.store.get(alarm_id)
    if alarm is None:
        raise HTTPException(404, i18n.t("API_ALARM_NOT_FOUND"))
    alarms.store.remove([alarm])
    return {"ok": True}


@router.post("/api/push/subscribe")
async def push_subscribe(sub: dict):
    try:
        push.subscribe(sub)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True}


class Endpoint(BaseModel):
    endpoint: str


@router.post("/api/push/unsubscribe")
async def push_unsubscribe(body: Endpoint):
    push.unsubscribe(body.endpoint)
    return {"ok": True}


@router.post("/api/push/test")
async def push_test():
    n = await push.send({"title": "Minnie", "body": i18n.t("PUSH_TEST_BODY"), "tag": "test", "url": "/"}, ttl=60)
    return {"sent": n}


@router.get("/ca.crt")
async def ca_cert():
    path = os.path.join(config.CERTS_DIR, "ca.crt")
    if not os.path.exists(path):
        raise HTTPException(404, "CA ainda não gerada (HTTPS_PORT=0?)")
    return FileResponse(path, media_type="application/x-x509-ca-cert", filename="minnie-ca.crt")

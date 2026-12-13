"""
Push notification (Web Push com VAPID) para os alarmes: chega ao celular mesmo com o PWA fechado.

As chaves VAPID são geradas na 1ª execução (VAPID_KEY_FILE). As assinaturas (uma por navegador/
aparelho) ficam em PUSH_FILE. O envio passa pelo serviço de push do navegador (FCM no Chrome,
Mozilla, Apple), então o PC precisa de internet.
"""
import asyncio
import base64
import json
import logging
import os
from datetime import datetime

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid
from pywebpush import WebPushException, webpush

import config
import i18n
import timeparse

log = logging.getLogger("push")

SEND_TIMEOUT_S = 10


class PushService:
    def __init__(self, key_file: str, subs_file: str):
        self.subs_file = subs_file
        self.vapid = self._load_vapid(key_file)
        raw = self.vapid.public_key.public_bytes(serialization.Encoding.X962,
                                                 serialization.PublicFormat.UncompressedPoint)
        self.public_key = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
        self.subs: dict[str, dict] = self._load_subs()

    @staticmethod
    def _load_vapid(path: str) -> Vapid:
        if os.path.exists(path):
            return Vapid.from_file(path)
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        vapid = Vapid()
        vapid.generate_keys()
        vapid.save_key(path)
        os.chmod(path, 0o600)
        log.info("chaves VAPID criadas em %s", path)
        return vapid

    def _load_subs(self) -> dict[str, dict]:
        try:
            with open(self.subs_file, encoding="utf-8") as f:
                return {s["endpoint"]: s for s in json.load(f)}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log.error("não consegui ler %s (%s): começando sem assinaturas", self.subs_file, exc)
            return {}

    def _save(self):
        os.makedirs(os.path.dirname(self.subs_file) or ".", exist_ok=True)
        tmp = f"{self.subs_file}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(list(self.subs.values()), f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.subs_file)

    def subscribe(self, sub: dict):
        if not sub.get("endpoint") or not (sub.get("keys") or {}).get("p256dh"):
            raise ValueError("assinatura inválida")
        new = sub["endpoint"] not in self.subs
        self.subs[sub["endpoint"]] = {"endpoint": sub["endpoint"], "keys": sub["keys"]}
        self._save()
        if new:
            log.info("assinatura de push registrada (%d no total)", len(self.subs))

    def unsubscribe(self, endpoint: str):
        if self.subs.pop(endpoint, None):
            self._save()
            log.info("assinatura de push removida (%d no total)", len(self.subs))

    def _send_one(self, sub: dict, payload: str, ttl: int) -> bool:
        """Devolve False se a assinatura não vale mais (404/410)."""
        try:
            webpush(sub, payload, vapid_private_key=self.vapid, vapid_claims={"sub": config.PUSH_SUBJECT},
                    ttl=ttl, headers={"Urgency": "high"}, timeout=SEND_TIMEOUT_S)
            return True
        except WebPushException as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status in (404, 410):
                return False
            log.error("falha no push (%s): %s", status, exc)
        except Exception as exc:  # noqa: BLE001 (rede, timeout)
            log.error("falha no push: %s", exc)
        return True

    async def send(self, payload: dict, ttl: int = 600) -> int:
        """Manda para todas as assinaturas; devolve quantas aceitaram (ou deram erro temporário)."""
        subs = list(self.subs.values())
        if not subs:
            return 0
        data = json.dumps(payload, ensure_ascii=False)
        results = await asyncio.gather(*(asyncio.to_thread(self._send_one, s, data, ttl) for s in subs))
        gone = [s["endpoint"] for s, ok in zip(subs, results) if not ok]
        for endpoint in gone:
            self.subs.pop(endpoint, None)
        if gone:
            self._save()
            log.info("%d assinatura(s) expirada(s) removida(s)", len(gone))
        return sum(results)

    async def notify_alarm(self, alarm) -> None:
        at = datetime.fromtimestamp(alarm.at, timeparse.TZ)
        n = await self.send(
            {
                "title": alarm.label[:1].upper() + alarm.label[1:] if alarm.label else i18n.t("PUSH_ALARM_TITLE"),
                "body": i18n.t("PUSH_ALARM_BODY_LABEL" if alarm.label else "PUSH_ALARM_BODY", time=f"{at:%H:%M}"),
                "tag": f"alarm-{alarm.id}",
                "url": "/",
            },
            ttl=int(config.ALARM_MISSED_GRACE_S),
        )
        if n:
            log.info("push do alarme %s enviado para %d aparelho(s)", alarm.id, n)


service = PushService(config.VAPID_KEY_FILE, config.PUSH_FILE)

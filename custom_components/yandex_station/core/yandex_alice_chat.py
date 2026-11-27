"""Text dialog with Alice through the yandex.ru/alice web chat.

Speakers no longer return Alice text answers over local glagol (issue #631),
but the web chat still does. The question is sent over the chat websocket
(Vins.TextInput) and the answer is read from the dialog history over HTTP.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid

from .yandex_session import YandexSession

_LOGGER = logging.getLogger(__name__)

APP_ID = "ru.yandex.webstandalone.desktop"
# public API key of the yandex.ru/alice web client
API_KEY = "effd5a3f-fd42-4a18-83a1-61766a6d0924"
UNI_WS = "wss://yandex.ru/alice/uni.ws"
READ_DIALOG = "https://yandex.ru/alice/rpc/dialog/read_dialog"

SUPPORTED_FEATURES = [
    "background_response_streaming_for_dialog_controls",
    "background_response_streaming_in_read_dialog",
    "background_response_streaming",
    "reminders_and_todos",
    "supports_streaming_response",
    "supports_markdown_response",
    "supported_save_chathistory",
    "supported_load_chathistory",
    "supports_unlimited_dialogs_creation",
    "supports_default_dialog_as_dedicated",
]
EXPERIMENTS = [
    "standalone_alice_2_0",
    "exp_flag_chat_dialog_history",
    "enable_parallel_requests_to_chats",
    "enable_external_skills_for_webdesktop_and_webtouch",
]


class AliceChat:
    def __init__(self, session: YandexSession, timezone: str = "Europe/Moscow"):
        self.session = session
        self.timezone = timezone
        # stable per HA instance is not required, web client uses random uuid
        self.uuid = uuid.uuid4().hex
        self.prev_request_id: str | None = None

    def _application(self) -> dict:
        return {
            "app_id": APP_ID,
            "uuid": self.uuid,
            "device_id": self.uuid,
            "lang": "ru",
            "timezone": self.timezone,
        }

    def _headers(self) -> dict:
        return {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Origin": "https://yandex.ru",
            "X-Ya-App-Id": APP_ID,
            "X-Ya-Uuid": self.uuid,
            "X-Ya-Device-Id": self.uuid,
            "X-Ya-Language": "ru",
            "X-Ya-Supported-Features": ",".join(SUPPORTED_FEATURES),
            "X-Ya-Application": json.dumps(self._application()),
            "X-Ya-Experiments": json.dumps(EXPERIMENTS),
        }

    async def read_dialog(self, dialog_id: str, limit: int = 10) -> dict:
        r = await self.session._post(
            READ_DIALOG,
            json={
                "dialog_id": dialog_id,
                "ts_max_ms": 9007199254740991,
                "limit": limit,
            },
            headers=self._headers(),
            timeout=15.0,
        )
        if r.status != 200:
            raise Exception(f"read_dialog return {r.status}: {(await r.text())[:200]}")
        return await r.json()

    @staticmethod
    def find_response(data: dict, request_id: str) -> str | None:
        # answer is streamed, skip it until the last part is received
        inflight = (data.get("inflight_messages") or {}).get("messages") or []
        for msg in inflight:
            deferred = msg.get("deferred_alice_response")
            if (
                deferred
                and deferred.get("request_id") == request_id
                and not deferred.get("is_last")
            ):
                return None

        for msg in data.get("messages") or []:
            if msg.get("request_id") != request_id:
                continue
            response = (msg.get("content") or {}).get("response")
            if response and (text := response.get("plain_response_text")):
                return text
        return None

    def _event(self, namespace: str, name: str, payload: dict, seq: int) -> str:
        header = {
            "namespace": namespace,
            "name": name,
            "messageId": str(uuid.uuid4()),
            "seqNumber": seq,
        }
        return json.dumps({"event": {"header": header, "payload": payload}})

    async def ask(self, dialog_id: str, text: str, timeout: float = 30) -> str | None:
        """Send text to chat dialog and return Alice plain text answer."""
        request_id = str(uuid.uuid4())
        now = time.time()

        sync_state = {
            "auth_token": API_KEY,
            "uuid": self.uuid,
            "vins": {
                "application": {
                    "app_id": APP_ID,
                    "platform": "linux",
                    "device_id": self.uuid,
                }
            },
            "supported_features": SUPPORTED_FEATURES,
            "request": {"experiments": EXPERIMENTS},
        }
        text_input = {
            "application": {
                "app_id": APP_ID,
                "app_version": "unknown",
                "platform": "linux",
                "os_version": "unknown",
                "uuid": self.uuid,
                "device_id": self.uuid,
                "lang": "ru-RU",
                "client_time": time.strftime("%Y%m%dT%H%M%S", time.gmtime(now)),
                "timezone": self.timezone,
                "timestamp": str(int(now)),
            },
            "header": {
                "request_id": request_id,
                "dialog_id": dialog_id,
                "dialog_type": 2,
            },
            "request": {
                "event": {"type": "text_input", "text": text},
                "voice_session": False,
                "experiments": EXPERIMENTS,
                "additional_options": {
                    "origin_domain": "yandex.ru",
                    "supported_features": SUPPORTED_FEATURES,
                },
            },
        }
        if self.prev_request_id:
            text_input["header"]["prev_req_id"] = self.prev_request_id

        _LOGGER.debug(f"Alice chat => {dialog_id} | {text}")

        ws = await self.session.ws_connect(
            UNI_WS, headers={"Origin": "https://yandex.ru"}, heartbeat=30
        )
        try:
            await ws.send_str(self._event("System", "SynchronizeState", sync_state, 1))
            await ws.send_str(self._event("Vins", "TextInput", text_input, 2))

            deadline = time.time() + timeout
            while time.time() < deadline:
                if ws.closed:
                    await asyncio.sleep(1)
                else:
                    # log what server pushes, it helps to debug protocol changes
                    try:
                        msg = await ws.receive(timeout=1)
                        if msg.type.name == "TEXT":
                            _LOGGER.debug(f"Alice chat <= ws | {msg.data[:500]}")
                        else:
                            _LOGGER.debug(f"Alice chat <= ws {msg.type.name} {msg.data}")
                    except asyncio.TimeoutError:
                        pass

                data = await self.read_dialog(dialog_id)
                if answer := self.find_response(data, request_id):
                    _LOGGER.debug(f"Alice chat <= {dialog_id} | {answer}")
                    self.prev_request_id = request_id
                    return answer
        finally:
            await ws.close()

        _LOGGER.warning(f"Alice chat: no answer in {timeout}s for: {text}")
        return None

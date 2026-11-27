"""Alice shopping list over the Alice web chat (see core/yandex_alice_chat.py)."""

from __future__ import annotations

import asyncio
import logging
import re
import uuid

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from ..core.yandex_alice_chat import AliceChat
from ..core.yandex_quasar import YandexQuasar

_LOGGER = logging.getLogger(__package__)

STORE_KEY = "yandex_station.alice_chat"

LIST_REQUEST = (
    "Перечисли пункты моего списка покупок по одному в строке, "
    "без нумерации и комментариев. Если список пуст, напиши только ПУСТО"
)

RE_BULLET = re.compile(r"^(\d+[.)]|[-•*—–])\s*")


def parse_list(text: str) -> list[str] | None:
    """Parse Alice answer to LIST_REQUEST. None if it doesn't look like a list."""
    text = text.strip()
    if text.strip(" .!").upper() == "ПУСТО":
        return []

    items = []
    for line in text.splitlines():
        line = RE_BULLET.sub("", line.strip()).strip()
        if not line:
            continue
        # protection from free text answers: they must not wipe HA list
        if len(line) > 60 or len(line.split()) > 6 or line.endswith(("?", ":")):
            return None
        items.append(line)

    if not items or len(items) > 100:
        return None
    return items


def key(name: str) -> str:
    return " ".join(name.lower().replace("ё", "е").split())


class AliceShopping:
    def __init__(self, hass: HomeAssistant, quasar: YandexQuasar):
        self.hass = hass
        self.chat = AliceChat(quasar.session, hass.config.time_zone or "Europe/Moscow")
        self.dialog_id: str | None = None
        # one sync at a time, chat answers are read by request order
        self.lock = asyncio.Lock()

    async def _dialog_id(self) -> str:
        if self.dialog_id:
            return self.dialog_id
        store = Store(self.hass, 1, STORE_KEY)
        data = await store.async_load() or {}
        if not data.get("dialog_id"):
            # web client also generates dialog id for new chat on client side
            data["dialog_id"] = str(uuid.uuid4())
            await store.async_save(data)
        self.dialog_id = data["dialog_id"]
        return self.dialog_id

    async def get_items(self) -> list[str] | None:
        answer = await self.chat.ask(await self._dialog_id(), LIST_REQUEST)
        if answer is None:
            return None
        items = parse_list(answer)
        if items is None:
            _LOGGER.warning(f"Alice shopping list: unexpected answer: {answer[:300]}")
        return items

    async def add_item(self, name: str):
        await self.chat.ask(await self._dialog_id(), f"Добавь в список покупок {name}")

    async def remove_item(self, name: str):
        await self.chat.ask(await self._dialog_id(), f"Удали из списка покупок {name}")


def get_alice_shopping(hass: HomeAssistant, quasar: YandexQuasar) -> AliceShopping:
    cache = hass.data.setdefault("yandex_station_alice_shopping", {})
    if id(quasar) not in cache:
        cache[id(quasar)] = AliceShopping(hass, quasar)
    return cache[id(quasar)]

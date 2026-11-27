import logging

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from ..core.yandex_quasar import YandexQuasar
from .alice_shopping import get_alice_shopping, key

_LOGGER = logging.getLogger(__package__)

STORE_VERSION = 1
STORE_KEY = "yandex_station.todo"


async def get_todo_items(hass: HomeAssistant, entity_id: str) -> list[dict]:
    response = await hass.services.async_call(
        "todo",
        "get_items",
        {"entity_id": entity_id},
        blocking=True,
        return_response=True,
    )

    if not response:
        return []

    data = response.get(entity_id)

    if not data:
        return []

    return data.get("items", [])


async def todo_save(hass: HomeAssistant, entity_id: str, alice_items: list[str]):
    items = await get_todo_items(hass, entity_id)

    existing = {key(i["summary"]): i for i in items if i.get("summary")}
    alice_keys = {key(i) for i in alice_items}

    # Удаляем отсутствующие
    for k, item in existing.items():
        summary = item["summary"]
        if k not in alice_keys:
            uid = item.get("uid") or item.get("id") or item.get("item_id")

            if uid:
                try:
                    await hass.services.async_call(
                        "todo",
                        "remove_item",
                        {"entity_id": entity_id, "item": uid},
                        blocking=True,
                    )
                except Exception:
                    _LOGGER.exception("Failed to remove todo item: %s", summary)

    # Добавляем новые
    for summary in alice_items:
        if key(summary) not in existing:
            try:
                await hass.services.async_call(
                    "todo",
                    "add_item",
                    {"entity_id": entity_id, "item": summary},
                    blocking=True,
                )
            except Exception:
                _LOGGER.exception("Failed to add todo item: %s", summary)


async def shopping_sync(
    hass: HomeAssistant, quasar: YandexQuasar, entity_id: str
) -> None:
    alice = get_alice_shopping(hass, quasar)

    async with alice.lock:
        try:
            # Элементы из списка Home Assistant
            items = await get_todo_items(hass, entity_id)

            alice_items = await alice.get_items()
            if alice_items is None:
                return
            alice_keys = {key(i) for i in alice_items}

            store = Store(hass, STORE_VERSION, STORE_KEY)
            store_data = await store.async_load() or {}

            # Элементы ранее синхронизированные с алисой
            previous = {key(i) for i in store_data.get(entity_id) or []}
            current = {key(i["summary"]) for i in items if i.get("summary")}

            for_remove = {}

            # Помечены как завершенные
            for item in items:
                summary = item.get("summary")
                if summary and item.get("status") == "completed":
                    if key(summary) in alice_keys:
                        for_remove[key(summary)] = summary

            # Удалены пользователем из ToDo
            for name in alice_items:
                if key(name) in previous and key(name) not in current:
                    for_remove[key(name)] = name

            for name in for_remove.values():
                await alice.remove_item(name)

            # Добавляем новые элементы
            for_add = [
                summary
                for item in items
                if (summary := item.get("summary"))
                and item.get("status", "needs_action") != "completed"
                and key(summary) not in alice_keys
                # раньше был у Алисы, но там его удалили
                and key(summary) not in previous
            ]
            for name in for_add:
                await alice.add_item(name)

            if for_remove or for_add:
                alice_items = await alice.get_items()
                if alice_items is None:
                    return

            # Сохраняем изменения из Алисы в ToDo
            await todo_save(hass, entity_id, alice_items)

            # Обновляем Store
            store_data[entity_id] = alice_items
            await store.async_save(store_data)

        except Exception as e:
            _LOGGER.error("todo_sync", exc_info=e)

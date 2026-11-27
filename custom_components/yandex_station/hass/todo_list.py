import logging

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from ..core.yandex_quasar import YandexQuasar
from .shopping_list import note_items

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

    existing = {item.get("summary"): item for item in items if item.get("summary")}

    # Удаляем отсутствующие
    for summary, item in existing.items():
        if summary not in alice_items:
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
        if summary not in existing:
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
    try:
        # Элементы из списка Home Assistant
        items = await get_todo_items(hass, entity_id)

        note = await quasar.get_shopping_note()
        if note is None:
            return

        note_id = note["note_id"]
        alice = note_items(note)  # {текст: subtask_id}
        _LOGGER.debug(f"todo_sync: Alice items {list(alice)}")

        store = Store(hass, STORE_VERSION, STORE_KEY)
        store_data = await store.async_load() or {}

        # Элементы ранее синхронизированные с алисой
        previous_alice_items = set(store_data.get(entity_id) or [])
        current_todo_items = {i["summary"] for i in items if i.get("summary")}

        for_remove = set()

        # Помечены как завершенные
        for item in items:
            summary = item.get("summary")
            if summary in alice and item.get("status") == "completed":
                for_remove.add(summary)

        # Удалены пользователем из ToDo
        for summary in previous_alice_items - current_todo_items:
            if summary in alice:
                for_remove.add(summary)

        for summary in for_remove:
            await quasar.delete_note_item(note_id, alice[summary])

        # Добавляем новые элементы
        for_add = [
            summary
            for item in items
            if (summary := item.get("summary"))
            and item.get("status", "needs_action") != "completed"
            and summary not in alice
            # раньше был у Алисы, но там его удалили
            and summary not in previous_alice_items
        ]
        for summary in for_add:
            await quasar.add_note_item(note_id, summary)

        if for_remove or for_add:
            note = await quasar.get_shopping_note()
            if note is None:
                return
            alice = note_items(note)

        # Сохраняем изменения из Алисы в ToDo
        await todo_save(hass, entity_id, list(alice))

        # Обновляем Store
        store_data[entity_id] = list(alice)
        await store.async_save(store_data)

    except Exception as e:
        _LOGGER.error("todo_sync", exc_info=e)

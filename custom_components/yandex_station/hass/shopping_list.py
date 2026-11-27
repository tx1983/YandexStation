import logging
import uuid

from homeassistant.components.shopping_list import ShoppingData
from homeassistant.core import HomeAssistant

from ..core.yandex_quasar import YandexQuasar
from .alice_shopping import get_alice_shopping, key

try:
    from homeassistant.const import EVENT_SHOPPING_LIST_UPDATED
except ImportError:
    EVENT_SHOPPING_LIST_UPDATED = "shopping_list_updated"

_LOGGER = logging.getLogger(__package__)


def shopping_save(hass: HomeAssistant, shopping_data: ShoppingData, alice_items):
    # items that came from Alice get "alice" id prefix, so they will not be
    # added back to Alice if they are later removed there
    new_items = {
        name: {"name": name, "id": f"alice{uuid.uuid4().hex}", "complete": False}
        for name in alice_items
    }
    old_items = {i["name"]: i for i in shopping_data.items}

    shopping_data.items = list(new_items.values())
    hass.async_add_executor_job(shopping_data.save)

    # noinspection PyProtectedMember
    shopping_data._async_notify()

    for name, item in old_items.items():
        if name not in new_items:
            hass.bus.async_fire(
                EVENT_SHOPPING_LIST_UPDATED, {"action": "remove", "item": item}
            )

    for name, item in new_items.items():
        if name not in old_items:
            hass.bus.async_fire(
                EVENT_SHOPPING_LIST_UPDATED, {"action": "add", "item": item}
            )


async def shopping_sync(hass: HomeAssistant, quasar: YandexQuasar):
    entries = hass.config_entries.async_entries("shopping_list")
    if not entries:
        return

    alice = get_alice_shopping(hass, quasar)

    async with alice.lock:
        try:
            # magic for support new version after HA 2026.5 and old version
            data = getattr(entries[0], "runtime_data", hass.data.get("shopping_list"))

            alice_items = await alice.get_items()
            if alice_items is None:
                return
            alice_keys = {key(i) for i in alice_items}

            changed = False

            # completed in HA => remove from Alice
            for item in data.items:
                if item["complete"] and key(item["name"]) in alice_keys:
                    await alice.remove_item(item["name"])
                    changed = True

            # new in HA (not from Alice) => add to Alice
            for item in data.items:
                if (
                    not item["complete"]
                    and key(item["name"]) not in alice_keys
                    and not item["id"].startswith("alice")
                ):
                    await alice.add_item(item["name"])
                    changed = True

            if changed:
                alice_items = await alice.get_items()
                if alice_items is None:
                    return

            shopping_save(hass, data, alice_items)
        except Exception as e:
            _LOGGER.error("shopping_sync", exc_info=e)

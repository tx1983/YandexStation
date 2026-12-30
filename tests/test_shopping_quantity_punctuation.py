"""Regression tests for Alice's punctuation normalization of piece counts."""
import asyncio
import unittest

from custom_components.yandex_station.core.yandex_shopping import (
    YandexShopping,
    item_key,
    parse_items,
)


NAME = "Картриджи для чистки Philips, 2 шт."
REMOTE_NAME = "картриджи для чистки philips 2 шт"
KEY = item_key(REMOTE_NAME)


class FakeShopping(YandexShopping):
    def __init__(self, before, after):
        super().__init__(None)
        self.before = before
        self.after = after
        self.commands = []

    async def items(self):
        return self.after if self.commands else self.before

    async def ask(self, text):
        self.commands.append(text)


class QuantityPunctuationTests(unittest.TestCase):
    def test_equivalent_forms(self):
        for name in (
            NAME, REMOTE_NAME, "Картриджи для чистки Philips 2 шт.",
            "Картриджи для чистки Philips, две шт.",
            "Картриджи для чистки Philips, 2 шт",
        ):
            with self.subTest(name=name):
                self.assertEqual(item_key(name), KEY)

    def test_distinct_products_quantities_and_units(self):
        for name in (
            "Картриджи для чистки Philips, 3 шт.",
            "Картриджи для чистки Braun, 2 шт.",
            "Картриджи для чистки Philips, 2 кг",
            "Картриджи для чистки Philips, 1,5 шт.",
        ):
            with self.subTest(name=name):
                self.assertNotEqual(item_key(name), KEY)
        self.assertNotEqual(item_key("масло 1,5 л"), item_key("масло 15 л"))
        self.assertNotEqual(item_key("фильтр A-2, 2 шт."), item_key("фильтр A2, 2 шт."))
        self.assertNotEqual(item_key("товар, модель 2"), item_key("товар модель 2"))

    def test_remote_duplicates_remain_guarded(self):
        with self.assertRaisesRegex(ValueError, "Ambiguous duplicate"):
            parse_items(f"В списке покупок 2 товара:\n1) {NAME}\n2) {REMOTE_NAME}")

    def test_add_existing_does_not_send_command(self):
        remote = {KEY: REMOTE_NAME}
        shopping = FakeShopping(remote, remote)
        self.assertEqual(asyncio.run(shopping.add(NAME)), remote)
        self.assertEqual(shopping.commands, [])

    def test_add_new_accepts_only_equivalent_name(self):
        remote = {KEY: REMOTE_NAME}
        shopping = FakeShopping({}, remote)
        self.assertEqual(asyncio.run(shopping.add(NAME)), remote)
        self.assertEqual(len(shopping.commands), 1)
        self.assertFalse(shopping.blocked)

    def test_wrong_quantity_still_blocks(self):
        wrong = "картриджи для чистки philips 3 шт"
        shopping = FakeShopping({}, {item_key(wrong): wrong})
        with self.assertRaisesRegex(ValueError, "Unexpected Alice addition"):
            asyncio.run(shopping.add(NAME))
        self.assertTrue(shopping.blocked)
        self.assertEqual(len(shopping.commands), 1)

    def test_unrelated_change_still_blocks(self):
        shopping = FakeShopping({}, {KEY: REMOTE_NAME, "молоко": "молоко"})
        with self.assertRaisesRegex(ValueError, "Unexpected Alice addition"):
            asyncio.run(shopping.add(NAME))
        self.assertTrue(shopping.blocked)

    def test_remove_equivalent_preserves_unrelated_item(self):
        other = {"молоко": "молоко"}
        shopping = FakeShopping({KEY: REMOTE_NAME, **other}, other)
        self.assertEqual(asyncio.run(shopping.remove(NAME)), other)
        self.assertFalse(shopping.blocked)
        self.assertEqual(len(shopping.commands), 1)


if __name__ == "__main__":
    unittest.main()

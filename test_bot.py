import tempfile
import asyncio
import sqlite3
from unittest.mock import MagicMock
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from datetime import datetime, timezone

import bot
import trading


def date(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


class BotTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(patch.object(bot, "DB", Path(folder.name) / "test.sqlite3"))
        self.enterContext(patch.object(bot.storage, "KEY", Path(folder.name) / "test.key"))
        bot.init_db()

    async def test_alerts(self):
        interaction = AsyncMock()
        interaction.user.id = 42
        self.assertFalse(bot.subscribed(42))
        await bot.BaroSettings(False).toggle.callback(interaction)
        self.assertTrue(bot.subscribed(42))
        trader = dict(activation=date(100), expiry=date(200), location="Kronia Relay (Saturn)")
        user = AsyncMock()
        with patch.object(bot.bot, "fetch_user", AsyncMock(return_value=user)), patch.object(bot, "time") as now:
            now.return_value = 90
            await bot.deliver_baro(trader)
            user.send.assert_not_awaited()
            now.return_value = 110
            await bot.deliver_baro(trader)
            bot.init_db()
            await bot.deliver_baro(trader)
            user.send.assert_awaited_once()
            await bot.BaroSettings(True).toggle.callback(interaction)
            self.assertFalse(bot.subscribed(42))
            self.assertEqual(bot.sql("SELECT * FROM baro_alerts"), [])
            trader.update(activation=date(300), expiry=date(400))
            now.return_value = 310
            await bot.deliver_baro(trader)
            user.send.assert_awaited_once()
            await bot.BaroSettings(False).toggle.callback(interaction)
            await bot.deliver_baro(trader)
            self.assertEqual(user.send.await_count, 2)
            await bot.personal_data.callback(interaction, True)
            self.assertFalse(bot.subscribed(42))
            self.assertTrue(interaction.response.send_message.call_args.kwargs["ephemeral"])

    def test_encrypted_migration(self):
        path = bot.DB.with_name("old.sqlite3")
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE panels(guild INTEGER PRIMARY KEY,channel INTEGER,message INTEGER)")
        db.execute("INSERT INTO panels VALUES (1,2,3)")
        db.commit()
        db.close()
        with patch.object(bot, "DB", path):
            bot.init_db()
            self.assertEqual(bot.sql("SELECT * FROM panels"), [(1, 2, 3)])
            original = path.read_bytes()
            self.assertTrue(original.startswith(bot.storage.HEADER))
            self.assertNotIn(b"SQLite format", original)
            with patch.object(bot.storage, "KEY", path.with_suffix(".missing")):
                with self.assertRaises(RuntimeError):
                    bot.init_db()
            self.assertEqual(original, path.read_bytes())

    async def test_rate(self):
        session = MagicMock()
        response = session.get.return_value.__aenter__.return_value
        response.status = 200
        response.raise_for_status = MagicMock()
        response.json.return_value = {"data": []}
        starts = []
        def capture(*args, **kwargs):
            starts.append(bot.monotonic())
            self.assertIn("Gribochelik", kwargs["headers"]["User-Agent"])
            return session.get.return_value
        session.get.side_effect = capture
        with patch.object(bot.bot, "http_session", session, create=True), patch.object(bot, "cache", {}), \
                patch.object(bot, "locks", {}), patch.object(bot, "next_market_request", 0):
            await asyncio.gather(*(bot.fetch(bot.MARKET + "/" + s, 30) for s in "abcda"))
            self.assertEqual(len(starts), 4)
            self.assertGreaterEqual(starts[-1] - starts[0], 1)
            response.status = 429
            response.headers = {"Retry-After": "5"}
            response.raise_for_status.side_effect = bot.aiohttp.ClientError()
            with self.assertRaises(bot.aiohttp.ClientError):
                await bot.fetch(bot.MARKET + "/e", 30)
            with self.assertRaises(bot.aiohttp.ClientError):
                await bot.fetch(bot.MARKET + "/f", 30)
            self.assertEqual(len(starts), 5)

    async def test_market(self):
        item = {"slug": "lex_prime_set", "i18n": {"ru": {"name": "Лекс Прайм: Комплект"},
                                                 "en": {"name": "Lex Prime Set"}}}
        for q in ["лекс пра", "Lex Prime", "lex_prime_set"]:
            self.assertEqual(trading.suggestions([item], q)[0].value, item["slug"])
        rows = [{"user": {"ingameName": "Test"}, "platinum": i} for i in range(10, 3, -1)]
        embed, view = trading.render(item, {"sell": rows}, bot.sql)
        self.assertIn("4 пл.", embed.description)
        self.assertIn("LexPrime.png", embed.thumbnail.url)
        self.assertEqual(len(view.children[0].options), 5)
        self.assertIn("/w Test", view.children[0].messages[0])
        with patch.object(trading, "time", return_value=trading.time() + 86400):
            self.assertIn("4–10", trading.history(bot.sql, item["slug"], 10, None))

    async def test_panel(self):
        self.assertTrue(bot.Panel().is_persistent())
        self.assertEqual(bot.ru.location("Kronia Relay (Saturn)"), "Реле Крония (Сатурн)")
        self.assertEqual(bot.ru.mission("Mobile Defense"), "Мобильная оборона")
        self.assertIn("токсин", bot.ru.modifier("Enemy Elemental Enhancement: Toxin"))
        help_request = AsyncMock()
        await bot.help_command.callback(help_request)
        fields = help_request.response.send_message.call_args.kwargs["embed"].fields
        self.assertNotIn("Управление сервером", [x.name for x in fields])

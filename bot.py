import asyncio
import logging
import os
import storage
import russian as ru
import trading
from pathlib import Path
from discord.ext import tasks
from datetime import datetime, timezone
from time import monotonic, time

import aiohttp
import discord
from discord import app_commands
from dotenv import load_dotenv

WORLD = "https://api.warframestat.us/pc/"
MARKET = "https://api.warframe.market/v2"
cache = {}
locks = {}
PROJECT = "https://github.com/E5cro/WarframeBot"
AGENT = f"Gribochelik/1.1 (+{PROJECT})"
next_market_request = 0.0


async def fetch(url, ttl):
    global next_market_request
    async with locks.setdefault(MARKET if url.startswith(MARKET) else url, asyncio.Lock()):
        deadline, data = cache.get(url, (0, None))
        if monotonic() < deadline:
            return data
        headers = {"Language": "ru", "Platform": "pc", "User-Agent": AGENT}
        market_request = url.startswith(MARKET + "/")
        if market_request:
            wait = next_market_request - monotonic()
            if wait > 0.37:
                raise aiohttp.ClientError("Warframe Market просит подождать")
            await asyncio.sleep(max(0, wait))
            next_market_request = monotonic() + 0.36
        timeout = 6 if "fissures" in url or url in (RAW_WORLD, NODES) else 30
        async with bot.http_session.get(url, headers=headers, timeout=timeout,
                                        allow_redirects=not market_request) as response:
            if market_request and response.status == 429:
                delay = response.headers.get("Retry-After", "")
                next_market_request = monotonic() + max(1, int(delay) if delay.isdecimal() else 60)
            response.raise_for_status()
            data = await response.json(content_type=None)
        if len(cache) > 256:
            cache.clear()
        cache[url] = monotonic() + ttl, data
        return data


def stamp(value):
    return int(datetime.fromisoformat(value).timestamp())


def relative(value):
    return f"<t:{stamp(value)}:R>"


def cycles(world):
    lines = []
    for key, name, field, yes, no in [
        ("cetusCycle", "Цетус", "isDay", "день", "ночь"),
        ("vallisCycle", "Долина Сфер", "isWarm", "тепло", "холод"),
        ("cambionCycle", "Деймос", "state", "Фасс", "Воум"),
    ]:
        cycle = world[key]
        state = cycle[field]
        if field == "state":
            state = state.lower() in ("fass", "фасс")
        current, following = (yes, no) if state else (no, yes)
        lines.append(f"**{name}** · {current} → {following} {relative(cycle['expiry'])}")
    return "\n".join(lines)


def baro(world):
    trader = world["voidTrader"]
    if stamp(trader["expiry"]) <= time():
        return "Торговец улетел. Ждём обновления расписания."
    active = stamp(trader["activation"]) <= time()
    event = "Отбытие" if active else "Прибытие"
    date = trader["expiry" if active else "activation"]
    return f"**{ru.location(trader['location'])}**\n{event} {relative(date)}"


def fissures(world):
    lines = []
    for f in sorted(world["fissures"], key=lambda x: stamp(x["expiry"])):
        if stamp(f["expiry"]) <= time():
            continue
        mode = " · Стальной путь" if f.get("isHard") else ""
        if f.get("isStorm"):
            mode += " · Шторм"
        tier = TIER_NAMES.get(f["tier"], f["tier"])
        lines.append(f"**{tier}** · {ru.location(f['node'])} · {ru.mission(f['missionType'])}{mode} · {relative(f['expiry'])}")
    return "\n".join(lines) or "Активных разрывов нет."


RAW_WORLD = "https://api.warframe.com/cdn/worldState.php"
NODES = "https://raw.githubusercontent.com/WFCD/warframe-worldstate-data/master/data/solNodes.json"
TIERS = dict(enumerate(("Лит", "Мезо", "Нео", "Акси", "Реквием", "Омния"), 1))
TIER_NAMES = dict(zip(("Lith", "Meso", "Neo", "Axi", "Requiem", "Omnia"), TIERS.values()))
DATA_ERRORS = (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError, AttributeError)


async def backup_fissures():
    raw, nodes = await asyncio.gather(fetch(RAW_WORLD, 30), fetch(NODES, 86400),
                                      return_exceptions=True)
    if isinstance(raw, Exception):
        raise raw
    if not isinstance(nodes, dict):
        nodes = {}
    rows = []
    for group, field in (("ActiveMissions", "Modifier"), ("VoidStorms", "ActiveMissionTier")):
        for mission in raw[group]:
            tier = mission.get(field, "")
            if not tier.startswith("VoidT"):
                continue
            node = mission["Node"]
            info = nodes.get(node, {})
            end = int(mission["Expiry"]["$date"]["$numberLong"]) / 1000
            rows.append({
                "tier": TIERS.get(int(tier[5:]), tier),
                "node": info.get("value") or node,
                "missionType": info.get("type") or mission.get("MissionType", "Рэйлджек"),
                "expiry": datetime.fromtimestamp(end, timezone.utc).isoformat(),
                "isHard": mission.get("Hard", False),
                "isStorm": group == "VoidStorms",
            })
    return fissures({"fissures": rows})


def sortie(world):
    mission = world["sortie"]
    boss = ru.BOSSES.get(mission["boss"], mission["boss"])
    lines = [f"**{boss}** · смена {relative(mission['expiry'])}"]
    for i, stage in enumerate(mission["variants"], 1):
        lines.append(f"{i}. {ru.location(stage['node'])} · {ru.mission(stage['missionType'])} · {ru.modifier(stage['modifier'])}")
    return "\n".join(lines)


async def items():
    return (await fetch(MARKET + "/items", 3600))["data"]


class Client(discord.Client):
    async def setup_hook(self):
        self.http_session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
        init_db()
        self.add_view(Panel())
        await tree.sync()
        refresh.start()
        notify_baro.start()

    async def close(self):
        refresh.cancel()
        notify_baro.cancel()
        if hasattr(self, "http_session"):
            await self.http_session.close()
        await super().close()

    async def on_ready(self):
        print(f"Бот подключён как {self.user}")


bot = Client(intents=discord.Intents.none())
tree = app_commands.CommandTree(bot)


async def world_data(renderer):
    if renderer is fissures:
        try:
            return fissures({"fissures": await fetch(WORLD + "fissures", 30)})
        except DATA_ERRORS as error:
            logging.warning("Разрывы: %s, переключение на Warframe", type(error).__name__)
            return await backup_fissures()
    keys = {
        cycles: ["cetusCycle", "vallisCycle", "cambionCycle"],
        baro: ["voidTrader"],
        sortie: ["sortie"],
    }[renderer]
    urls = [WORLD + key + "?language=ru" for key in keys]
    results = await asyncio.gather(*(fetch(url, 30) for url in urls))
    return renderer(dict(zip(keys, results)))


async def reply(interaction, title, renderer, *, private=False):
    await interaction.response.defer(ephemeral=private, thinking=True)
    try:
        body = await world_data(renderer)
    except DATA_ERRORS:
        logging.exception("Ошибка получения данных для %s", title)
        body = "Не удалось получить данные. Попробуйте ещё раз через минуту."
    body = ru.countdown(body)
    if len(body) > 4096:
        body = body[:4050].rsplit("\n", 1)[0] + "\nСписок сокращён."
    embed = card(title, body, ICONS.get(renderer, "Forma"))
    embed.set_footer(text="PC   •   Время на момент запроса")
    await interaction.followup.send(embed=embed, ephemeral=private)


def register(name, title, renderer):
    @tree.command(name=name, description=title)
    async def command(interaction: discord.Interaction):
        await reply(interaction, title, renderer)


register("циклы", "Циклы открытых миров", cycles)
register("баро", "Расписание Баро Ки’Тиира", baro)
register("разрывы", "Активные разрывы Бездны", fissures)
register("вылазка", "Ежедневная вылазка", sortie)


@tree.command(name="цена", description="Лучшие предложения на Warframe Market")
@app_commands.describe(предмет="Введите часть названия и выберите предмет из списка")
async def market(interaction: discord.Interaction, предмет: str):
    await interaction.response.defer()
    try:
        results = trading.search(await items(), предмет)
        if not results or not trading.normalize(предмет):
            return await interaction.followup.send("Предмет не найден. Попробуйте часть названия на русском или английском.")
        item = results[0]
        if len(results) > 1 and trading.normalize(предмет) not in {
            trading.normalize(trading.title(item, lang)) for lang in ("ru", "en")
        }:
            choices = "\n".join(trading.title(row) for row in results[:6])
            return await interaction.followup.send("Уточните предмет в списке подсказок.\n" + choices)
        orders = (await fetch(f"{MARKET}/orders/item/{item['slug']}/top", 30))["data"]
        embed, view = trading.render(item, orders, sql)
    except DATA_ERRORS:
        logging.exception("Ошибка рынка")
        return await interaction.followup.send("Рынок временно недоступен. Повторите запрос позже.")
    await interaction.followup.send(embed=embed, view=view)


@market.autocomplete("предмет")
async def lookup(interaction, current):
    if not current.strip():
        return []
    try:
        return trading.suggestions(await asyncio.wait_for(items(), timeout=1.9), current)
    except DATA_ERRORS:
        return []


DB = Path(__file__).with_name("panels.sqlite3")
ICONS = {cycles: "EquinoxPrime", sortie: "OroFusexF", baro: "OroFusexOrnamentB",
         fissures: "RelicLithD"}


def card(title, body, icon="OroFusexOrnamentB"):
    embed = discord.Embed(title=title, description=body, color=0xD6B678)
    embed.set_author(name="GRIBOCHELIK   /   ТЕННО")
    embed.set_thumbnail(url=f"https://cdn.warframestat.us/img/{icon}.png")
    return embed


def sql(query, args=()):
    return storage.execute(DB, query, args)


def init_db():
    sql("CREATE TABLE IF NOT EXISTS quotes (slug TEXT, day INTEGER, sell INTEGER, buy INTEGER, PRIMARY KEY(slug, day))")
    sql("CREATE TABLE IF NOT EXISTS baro_alerts (user INTEGER PRIMARY KEY, enabled INTEGER DEFAULT 0, last_visit INTEGER DEFAULT 0)")
    sql("DELETE FROM baro_alerts WHERE enabled=0")
    sql("DELETE FROM quotes WHERE day < ?", (int(time() // 86400) - 6,))
    sql("CREATE TABLE IF NOT EXISTS panels (guild INTEGER PRIMARY KEY, channel INTEGER, message INTEGER)")


async def dashboard():
    data = await asyncio.gather(*(world_data(f) for f in (cycles, baro, fissures, sortie)),
                                return_exceptions=True)
    embed = card("Система Истока", "Состояние мира   /   PC", "RelicLithD")
    for i, (name, value) in enumerate(zip(
            ("Циклы", "Баро Ки’Тиир", "Разрывы Бездны", "Вылазка"), data)):
        if isinstance(value, Exception):
            logging.warning("Панель %s — %s", name, type(value).__name__)
            value = "Нет связи с источником данных"
        elif i == 2 and value.startswith("**"):
            value = f"Активных разрывов — **{len(value.splitlines())}**"
        elif i == 3:
            value = value.splitlines()[0]
        embed.add_field(name=name.upper(), value=ru.countdown(value)[:1024], inline=i in (1, 2))
    updated = datetime.now(timezone.utc).strftime("%H:%M")
    embed.set_footer(text=f"Обновлено в {updated} UTC   •   Интервал 1 мин.")
    return embed


class Panel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Баро · уведомления", custom_id="world:baro")
    async def subscription(self, interaction, button):
        await preferences(interaction)

    @discord.ui.button(label="Обновить", custom_id="world:refresh", style=discord.ButtonStyle.primary)
    async def update(self, interaction, button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        if not sql("SELECT 1 FROM panels WHERE message=?", (interaction.message.id,)):
            return await interaction.followup.send("Панель отключена.", ephemeral=True)
        await interaction.message.edit(embed=await dashboard())
        await interaction.followup.send("Панель обновлена.", ephemeral=True)

    @discord.ui.button(label="Разрывы", custom_id="world:fissures")
    async def show_fissures(self, interaction, button):
        await reply(interaction, "Разрывы Бездны", fissures, private=True)

    @discord.ui.button(label="Вылазка", custom_id="world:sortie")
    async def show_sortie(self, interaction, button):
        await reply(interaction, "Этапы вылазки", sortie, private=True)


@tasks.loop(minutes=1)
async def refresh():
    for key, (deadline, _) in list(cache.items()):
        if deadline <= monotonic():
            cache.pop(key, None)
    if refresh.current_loop % 60 == 0:
        sql("DELETE FROM quotes WHERE day < ?", (int(time() // 86400) - 6,))
    rows = sql("SELECT channel, message FROM panels")
    if not rows:
        return
    embed = await dashboard()
    summary = embed.fields[2].value
    status = summary.replace("**", "") if summary.startswith("Активных") else "Состояние мира"
    if status != getattr(bot, "last_status", None):
        try:
            await bot.change_presence(activity=discord.Activity(
                type=discord.ActivityType.watching, name=status))
            bot.last_status = status
        except (discord.DiscordException, OSError):
            logging.exception("Ошибка обновления статуса")
    for channel, message in rows:
        try:
            await bot.get_partial_messageable(channel).get_partial_message(message).edit(embed=embed, view=Panel())
        except discord.NotFound:
            sql("DELETE FROM panels WHERE message=?", (message,))
        except discord.HTTPException:
            logging.warning("Не удалось обновить панель")


@refresh.before_loop
async def ready():
    await bot.wait_until_ready()


panel_lock = asyncio.Lock()


@tree.command(name="панель", description="Разместить панель мира в этом канале или отключить её")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(отключить="Остановить обновления и убрать панель")
async def panel(interaction: discord.Interaction, отключить: bool = False):
    if not interaction.permissions.manage_guild:
        return await interaction.response.send_message("Нужно право «Управлять сервером».", ephemeral=True)
    await interaction.response.defer(ephemeral=True, thinking=True)
    guild = interaction.guild_id
    async with panel_lock:
        rows = sql("SELECT channel, message FROM panels WHERE guild=?", (guild,))
        try:
            if rows:
                channel, message = rows[0]
                old = bot.get_partial_messageable(channel).get_partial_message(message)
                try:
                    if отключить:
                        await old.delete()
                    else:
                        return await interaction.followup.send(
                            f"Панель уже есть в <#{channel}>. Для переноса сначала отключите её.",
                            ephemeral=True)
                except discord.NotFound:
                    pass
                sql("DELETE FROM panels WHERE guild=?", (guild,))
            if отключить:
                return await interaction.followup.send("Панель отключена.", ephemeral=True)
            msg = await interaction.channel.send(embed=await dashboard(), view=Panel())
            sql("INSERT INTO panels VALUES (?, ?, ?)", (guild, msg.channel.id, msg.id))
            await interaction.followup.send("Панель создана.", ephemeral=True)
        except discord.HTTPException:
            await interaction.followup.send("Проверьте доступ бота к каналу и право встраивать ссылки.", ephemeral=True)


def subscribed(uid):
    return bool(sql("SELECT 1 FROM baro_alerts WHERE user=? AND enabled=1", (uid,)))


def forget(uid):
    sql("DELETE FROM baro_alerts WHERE user=?", (uid,))


class BaroSettings(discord.ui.View):
    def __init__(self, active):
        super().__init__(timeout=300)
        self.active = active
        self.toggle.label = "Отключить" if active else "Подписаться"
        self.toggle.style = discord.ButtonStyle.secondary if active else discord.ButtonStyle.success

    @discord.ui.button(label="Подписаться")
    async def toggle(self, interaction, button):
        uid = interaction.user.id
        if self.active:
            forget(uid)
        else:
            sql("INSERT OR IGNORE INTO baro_alerts(user,enabled) VALUES (?,1)", (uid,))
        await preferences(interaction, edit=True)


async def preferences(interaction, edit=False):
    active = subscribed(interaction.user.id)
    state = "включены" if active else "отключены"
    embed = card("Прибытие Баро Ки’Тиира", f"Личные уведомления **{state}**.\n\n"
                 "Одно сообщение за визит с местом встречи и временем отбытия. "
                 "Если Баро уже здесь, уведомление придёт при ближайшей проверке. "
                 "Разрешите личные сообщения от участников сервера. При отписке запись удаляется.\n"
                 f"[Обработка данных]({PROJECT}/blob/main/PRIVACY.md)")
    if edit:
        await interaction.response.edit_message(embed=embed, view=BaroSettings(active))
    else:
        await interaction.response.send_message(embed=embed, view=BaroSettings(active), ephemeral=True)


@tree.command(name="уведомления", description="Включить или отключить личное сообщение о прибытии Баро")
async def notifications(interaction: discord.Interaction):
    await preferences(interaction)


async def deliver_baro(trader):
    visit, end = stamp(trader["activation"]), stamp(trader["expiry"])
    if not visit <= time() < end:
        return
    for (uid,) in sql("SELECT user FROM baro_alerts WHERE enabled=1 AND last_visit<?", (visit,)):
        if time() >= end or not subscribed(uid):
            continue
        try:
            user = await bot.fetch_user(uid)
            if not subscribed(uid):
                continue
            info = f"**{ru.location(trader['location'])}**\nОтбытие {relative(trader['expiry'])}"
            embed = card("Баро Ки’Тиир прибыл", ru.countdown(info))
            embed.set_footer(text="Время на момент отправки   •   Настройки в /уведомления")
            await user.send(embed=embed)
        except (discord.Forbidden, discord.NotFound):
            forget(uid)
        except discord.HTTPException:
            logging.warning("Не удалось доставить уведомление Баро, повторим позже")
        else:
            sql("UPDATE baro_alerts SET last_visit=? WHERE user=?", (visit, uid))


@tasks.loop(minutes=1)
async def notify_baro():
    if not sql("SELECT 1 FROM baro_alerts WHERE enabled=1 LIMIT 1"):
        return
    try:
        await deliver_baro(await fetch(WORLD + "voidTrader?language=ru", 30))
    except DATA_ERRORS:
        logging.warning("Расписание Баро недоступно")


@notify_baro.before_loop
async def wait_baro():
    await bot.wait_until_ready()


def policies():
    return (f"[Конфиденциальность]({PROJECT}/blob/main/PRIVACY.md)   ·   "
            f"[Условия использования]({PROJECT}/blob/main/TERMS.md)")


@tree.command(name="данные", description="Проверить подписку и удалить свои данные из базы бота")
@app_commands.describe(удалить="Удалить подписку и отметку о доставке без возможности отмены")
async def personal_data(interaction: discord.Interaction, удалить: bool = False):
    uid = interaction.user.id
    active = subscribed(uid)
    if удалить:
        forget(uid)
        text = "Подписка и отметка о доставке удалены." if active else "Записи о подписке нет."
    elif active:
        text = ("Подписка на Баро включена. Хранятся ваш ID Discord и отметка о последнем визите. "
                "Чтобы удалить запись, выберите в /данные параметр «удалить» → True.")
    else:
        text = "Записи о подписке нет. История цен хранится без привязки к пользователям."
    await interaction.response.send_message(text + "\n" + policies(), ephemeral=True)


@tree.command(name="помощь", description="Игровые команды и поиск цен")
async def help_command(interaction: discord.Interaction):
    embed = card("Справочник команд", "Система Истока   /   PC")
    embed.add_field(name="Мир", inline=False, value=(
        "**/циклы** — смена фаз на трёх локациях\n**/баро** — расписание торговца\n"
        "**/разрывы** — миссии и время окончания\n**/вылазка** — этапы и условия"))
    embed.add_field(name="Торговля", value=(
        "**/цена** — начните вводить `Лекс Прайм` или `Lex Prime` и выберите предмет. "
        "В карточке выберите продавца, чтобы получить текст для игрового чата."), inline=False)
    embed.add_field(name="Личные сообщения", value="**/уведомления** — подписка на прибытие Баро Ки’Тиира.", inline=False)
    embed.add_field(name="Ваши данные", value="**/данные** — проверить или удалить подписку.\n" + policies(), inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)


if __name__ == "__main__":
    load_dotenv()
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token:
        raise SystemExit("Укажите DISCORD_TOKEN в файле .env")
    bot.run(token)

import re
from functools import lru_cache
from time import time
from urllib.parse import quote

import discord
from discord import app_commands

from russian import IMAGES


@lru_cache(maxsize=40000)
def normalize(text):
    return " ".join(re.sub(r"[\W_]+", " ", text.casefold().replace("ё", "е")).split())


def title(item, lang="ru"):
    names = item["i18n"]
    return names.get(lang, {}).get("name") or names.get("en", {}).get("name") or item["slug"]


def search(items, query):
    key = normalize(query)
    words = key.split()
    matches = []
    for item in items:
        slug = item["slug"]
        names = [normalize(title(item, lang)) for lang in ("ru", "en")] + [normalize(slug)]
        if slug == query:
            return [item]
        if key in names:
            score = 0
        elif any(n.startswith(key) for n in names):
            score = 1
        elif all(w in " ".join(names) for w in words):
            score = 2
        else:
            continue
        matches.append((score, item))
    matches.sort(key=lambda pair: (pair[0], not pair[1]["slug"].endswith("_set"),
                                   len(title(pair[1])), title(pair[1])))
    return [item for _, item in matches[:25]]


def suggestions(items, query):
    return [app_commands.Choice(name=title(item)[:100], value=item["slug"])
            for item in search(items, query) if len(item["slug"]) <= 100]


def history(sql, slug, sell, buy):
    day = int(time() // 86400)
    sql("INSERT OR REPLACE INTO quotes VALUES (?,?,?,?)", (slug, day, sell, buy))
    rows = sql("SELECT day,sell,buy FROM quotes WHERE slug=? AND day>=? ORDER BY day",
               (slug, day - 6))
    values = {d: s for d, s, _ in rows if s is not None}
    if len(values) < 2:
        return "График появится после запросов в разные дни."
    low, high = min(values.values()), max(values.values())
    bars = "".join("·" if d not in values else "▁▂▃▄▅▆▇█"[
        round(7 * (values[d] - low) / max(1, high - low))] for d in range(day-6, day+1))
    return f"`{bars}`  {low}–{high} пл.  ·  точка означает пропуск"


class Contact(discord.ui.Select):
    def __init__(self, sellers, item):
        self.messages = []
        options = []
        for i, order in enumerate(sellers):
            user = order["user"]["ingameName"]
            price = order["platinum"]
            rank = f" (ранг {order['rank']})" if order.get("rank") is not None else ""
            options.append(discord.SelectOption(label=f"{user} · {price} пл.{rank}"[:100], value=str(i)))
            rank_en = f" (rank {order['rank']})" if rank else ""
            self.messages.append(f"/w {user} Hi! I want to buy: {title(item, 'en')}{rank_en} for {price} platinum. (warframe.market)")
        super().__init__(placeholder="Получить текст для продавца · 10 мин.", options=options)

    async def callback(self, interaction):
        line = self.messages[int(self.values[0])].replace("`", "")
        await interaction.response.send_message(
            f"Скопируйте в игровой чат. Сообщение ещё не отправлено.\n```\n{line}\n```", ephemeral=True)


def offers(orders, side):
    rows = [o for o in orders.get(side, []) if o.get("visible", True)
            and o.get("user", {}).get("ingameName") and o["user"].get("status") != "offline"]
    return sorted(rows, key=lambda x: x["platinum"], reverse=side == "buy")[:5]


def render(item, orders, sql):
    slug = item["slug"]
    url = "https://warframe.market/items/" + quote(slug)
    sell, buy = offers(orders, "sell"), offers(orders, "buy")
    ask = sell[0]["platinum"] if sell else None
    bid = buy[0]["platinum"] if buy else None
    def value(label, prefix, p):
        return f"{label} · нет заявок" if p is None else f"{label} {prefix} **{p} пл.**"
    embed = discord.Embed(title=title(item), url=url, color=0x65C6C1,
                          description=value("Продажа", "от", ask) + "   /   " + value("Покупка", "до", bid))
    embed.set_author(name="ТОРГОВЛЯ   /   WARFRAME MARKET")
    name = title(item, "en").casefold()
    icon = IMAGES.get(name) or IMAGES.get(name.removesuffix(" set"))
    if not icon and {"component", "blueprint"}.intersection(item.get("tags", [])):
        base = name
        while " " in base:
            base = base.rsplit(" ", 1)[0]
            if base in IMAGES:
                icon = IMAGES[base]
                embed.set_author(name="WARFRAME MARKET   /   НА ФОТО — ГОТОВЫЙ ПРЕДМЕТ")
                break
    if icon:
        embed.set_thumbnail(url="https://cdn.warframestat.us/img/" + quote(icon))
    else:
        asset = item["i18n"].get("en", {}).get("icon")
        if asset:
            embed.set_thumbnail(url="https://warframe.market/static/assets/" + quote(asset))
    for label, rows in (("Продавцы", sell), ("Покупатели", buy)):
        lines = []
        for o in rows:
            nick = discord.utils.escape_markdown(o["user"]["ingameName"])
            rank = f" · р. {o['rank']}" if o.get("rank") is not None else ""
            lines.append(f"**{o['platinum']}** · {nick}{rank}")
        embed.add_field(name=label, value="\n".join(lines) or "Нет заявок")
    if ask is not None or bid is not None:
        embed.add_field(name="Минимум продажи за 7 дней · по запросам бота",
                        value=history(sql, slug, ask, bid), inline=False)
    embed.set_footer(text="PC   •   Цены в платине   •   Заявки могут меняться")
    view = discord.ui.View(timeout=600)
    if sell:
        view.add_item(Contact(sell, item))
    view.add_item(discord.ui.Button(label="Открыть на рынке", url=url))
    return embed, view

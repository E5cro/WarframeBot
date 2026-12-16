import re
import json
from pathlib import Path
from time import time

LOCATIONS, IMAGES = json.loads(Path(__file__).with_name("catalog.json").read_text(encoding="utf8"))


REGIONS = {
    "Mercury": "Меркурий", "Venus": "Венера", "Earth": "Земля", "Mars": "Марс",
    "Phobos": "Фобос", "Deimos": "Деймос", "Ceres": "Церера", "Jupiter": "Юпитер",
    "Europa": "Европа", "Saturn": "Сатурн", "Uranus": "Уран", "Neptune": "Нептун",
    "Pluto": "Плутон", "Eris": "Эрида", "Sedna": "Седна", "Void": "Бездна",
    "Kuva Fortress": "Крепость Кувы", "Zariman": "Зариман", "Lua": "Луа",
    "Veil": "Вуаль", "Perita": "Перита", "Duviri": "Дувири",
}
RELAYS = {"Kronia": "Крония", "Larunda": "Ларунда", "Strata": "Страта",
          "Orcus": "Оркус", "Vesper": "Веспер", "Kuiper": "Койпер", "Leonov": "Леонов"}
MISSIONS = {
    "Defense": "Оборона", "Mobile Defense": "Мобильная оборона",
    "Exterminate": "Зачистка", "Extermination": "Зачистка", "Survival": "Выживание",
    "Capture": "Захват", "Rescue": "Спасение", "Spy": "Шпионаж", "Sabotage": "Диверсия",
    "Interception": "Перехват", "Excavation": "Раскопки", "Disruption": "Сбой",
    "Assassination": "Убийство", "Assault": "Штурм", "Hijack": "Угон",
    "Defection": "Перебежчики", "Infested Salvage": "Заражённые корабли",
    "Skirmish": "Стычка", "Void Cascade": "Каскад Бездны", "Void Flood": "Потоп Бездны",
    "Void Armageddon": "Армагеддон Бездны", "Alchemy": "Алхимия", "Convoy": "Конвой",
    "Engineer Defense": "Оборона инженера", "Mirror Defense": "Зеркальная оборона",
    "Conjunction Survival": "Выживание в совмещении", "Orphix": "Орфикс",
    "MT_MOBILE_DEFENSE": "Мобильная оборона", "MT_TERRITORY": "Перехват",
    "MT_INTEL": "Шпионаж", "MT_ARTIFACT": "Сбой", "MT_EXCAVATE": "Раскопки",
}
BOSSES = {
    "Councilor Vay Hek": "Советник Вэй Хек", "General Sargas Ruk": "Генерал Саргас Рук",
    "Captain Vor": "Капитан Вор", "Lieutenant Lech Kril": "Лейтенант Лех Крил",
    "Tyl Regor": "Тил Регор", "Kela De Thaym": "Кела Де Тэйм", "Alad V": "Алад V",
    "Mutalist Alad V": "Муталист Алад V", "Ambulas": "Амбулас", "The Sergeant": "Сержант",
    "Jackal": "Шакал", "Hyena Pack": "Стая Гиен", "Phorid": "Форид",
    "Lephantis": "Лефантис", "Raptor": "Раптор", "Nef Anyo": "Неф Эньо",
}
MODIFIERS = {
    "Augmented Enemy Armor": "Усиленная броня врагов", "Augmented Enemy Shields": "Усиленные щиты врагов",
    "Enhanced Enemy Shields": "Усиленные щиты врагов", "Eximus Stronghold": "Цитадель эксимусов",
    "Energy Reduction": "Снижение энергии", "Radiation Hazard": "Радиация",
    "Electromagnetic Anomalies": "Электромагнитные аномалии", "Extreme Cold": "Сильный холод",
    "Cryogenic Leakage": "Утечка криогена", "Dense Fog": "Густой туман",
    "Fire": "Пожар", "Low Gravity": "Низкая гравитация", "No Shields": "Без щитов",
    "Pistol Only": "Только пистолеты", "Rifle Only": "Только винтовки",
    "Bow Only": "Только луки", "Melee Only": "Только ближний бой",
    "Shotgun Only": "Только дробовики", "Sniper Only": "Только снайперские винтовки",
}
DAMAGE = {"Toxin": "токсин", "Slash": "разрез", "Impact": "удар", "Puncture": "пронзание",
          "Heat": "огонь", "Cold": "холод", "Electricity": "электричество", "Blast": "взрыв",
          "Radiation": "радиация", "Corrosive": "коррозия", "Gas": "газ",
          "Magnetic": "магнит", "Viral": "вирус"}


def location(value):
    if value in LOCATIONS:
        return LOCATIONS[value]
    name, sep, region = value.partition(" (")
    if name.endswith(" Relay"):
        relay = name.removesuffix(" Relay")
        name = "Реле " + RELAYS.get(relay, relay)
    if not sep:
        return REGIONS.get(name, name)
    region = region.removesuffix(")")
    return f"{name} ({REGIONS.get(region, region)})"


def mission(value):
    key = value.removeprefix("MT_").replace("_", " ").title()
    return MISSIONS.get(value, MISSIONS.get(key, value))


def modifier(value):
    value = value.replace("Assault Rifle Only", "Rifle Only").replace("Sniper Rifle Only", "Sniper Only")
    prefix, _, damage = value.partition(": ")
    if prefix in ("Enemy Elemental Enhancement", "Enemy Physical Enhancement") and damage:
        return "Усиленный урон врагов — " + DAMAGE.get(damage, damage)
    return MODIFIERS.get(value, value)


def countdown(text):
    now = int(time())

    def format_time(match):
        seconds = int(match[1]) - now
        if seconds <= 0:
            return "· ожидается обновление"
        minutes = (seconds + 59) // 60
        hours, mins = divmod(minutes, 60)
        days, hrs = divmod(hours, 24)
        if days:
            return f"через {days} д." + (f" {hrs} ч." if hrs else "")
        if hours:
            return f"через {hours} ч." + (f" {mins} мин." if mins else "")
        return f"через {minutes} мин."

    return re.sub(r"<t:(\d+):R>", format_time, text)

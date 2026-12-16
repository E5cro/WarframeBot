"""Rebuild local Russian location and item thumbnail indexes."""
import asyncio
import json
import lzma
from pathlib import Path

import aiohttp


async def build():
    images, locations = {}, {}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=45),
                                     connector=aiohttp.TCPConnector(limit=3),
                                     raise_for_status=True) as session:
        async def read(url):
            async with session.get(url) as response:
                return await response.read()

        async def regions(lang):
            data = await read(f"https://origin.warframe.com/PublicExport/index_{lang}.txt.lzma")
            index = lzma.LZMADecompressor().decompress(data).decode().splitlines()
            name = next(x for x in index if x.startswith("ExportRegions_"))
            raw = await read("https://content.warframe.com/PublicExport/Manifest/" + name)
            return {r["uniqueName"]: r for r in json.loads(raw, strict=False)["ExportRegions"]}

        en, ru = await asyncio.gather(regions("en"), regions("ru"))
        for key in en.keys() & ru.keys():
            a, b = en[key], ru[key]
            if not b.get("name") or not b.get("systemName"):
                continue
            location = f"{b['name'].strip()} ({b['systemName'].strip()})"
            locations[key] = location
            locations[f"{a['name']} ({a.get('systemName')})"] = location

        async def items(group):
            raw = await read("https://raw.githubusercontent.com/WFCD/warframe-items/master/data/json/" + group + ".json")
            for entry in json.loads(raw):
                icon = entry.get("imageName")
                if not icon or not entry.get("name"):
                    continue
                name = entry["name"].casefold()
                if group == "Relics" and name.endswith(" intact"):
                    name = name[:-7] + " relic"
                images[name] = icon
                for part in entry.get("components", []):
                    if part.get("imageName") and part.get("name"):
                        images[name + " " + part["name"].casefold()] = part["imageName"]

        groups = ("Warframes Primary Secondary Melee Mods Relics Arcanes Resources Misc "
                  "Sentinels Archwing Arch-Gun Arch-Melee Fish Pets Skins Gear").split()
        for group, result in zip(groups, await asyncio.gather(*map(items, groups), return_exceptions=True)):
            if result:
                print(group, str(result))
    if len(images) < 1000 or len(locations) < 100:
        raise ValueError("Incomplete catalog")
    print(len(images), len(locations), [images.get(k) for k in ("lex prime", "lith a1 relic", "serration")])
    Path(__file__).with_name("catalog.json").write_text(
        json.dumps([locations, images], sort_keys=True, ensure_ascii=False, indent=1), encoding="utf8")


if __name__ == "__main__":
    asyncio.run(build())

"""Sync the furniture and clothing catalog of the handbook from the gameta.gg Petit Planet wiki.

Builds, from the pages and data chunks the site serves to every visitor:

- ``client/src/data/handbook/furniture.json``: every piece of furniture with its category, size,
  colours, materials, set, prices, crafting cost and where it comes from.
- ``client/src/data/handbook/clothing.json``: the same for clothing, hair and makeup.
- ``client/src/data/handbook/locales/living.json``: the labels those two files use (categories,
  sets, colours, sources) in the other interface languages.

Items are keyed by the game's item id (``client/src/data/gametaItemNames.json``, see
``sync_gameta_item_names.py``, which runs first); their names in other languages are already in
``client/src/data/aggregator/locales/``.

The furniture list carries no crafting cost, so each piece's own page is read once. Downloads are
cached under ``.build/gameta``; delete that folder to read a new game version.

Usage: uv run --no-project python scripts/sync_living_catalog.py
"""

from __future__ import annotations

from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import html
import json
import re
from pathlib import Path

from sync_handbook_locales import HANDBOOK, LOCALE_CONFIG, LOCALES_OUT, ROOT, TARGET_LOCALES, chunk_index, fetch

type Json = None | bool | int | float | str | list[Json] | dict[str, Json]

ITEM_NAMES = ROOT / "client" / "src" / "data" / "gametaItemNames.json"
QUALITIES = {"grey": 1, "blue": 2, "purple": 3, "gold": 4, "prismatic": 5}
CRAFT = "手工图桌制作"
GLENN = "格连商店"
# The clothing list calls some places differently from the furniture list and the game: one name for each.
RENAMED = {
    "电视购": "络米电视购",
    "电视购盲盒": "络米电视购盲盒",
    "卡池": "星海唤舟获得",
    "卡池兑换": "星海唤舟兑换",
}
# The clothing list names currencies by an English key. The words are the ones each language's pages use.
CURRENCIES: dict[str, dict[str, str]] = {
    "Dough": {"zh": "碎钱", "en": "Dough", "zh-TW": "碎錢", "ja": "コイン", "ko": "코인", "vi": "Xu"},
    "Footprint": {"zh": "络米足迹", "en": "Footprint", "zh-TW": "絡米足跡", "ja": "トレイル", "ko": "발자취", "vi": "Dấu Chân"},
    "Yarn": {"zh": "小星线", "en": "Yarn", "zh-TW": "小星線", "ja": "毛糸", "ko": "털실", "vi": "Sợi Len"},
    "Bazaar Jelly": {"zh": "街乐果冻", "en": "Bazaar Jelly", "zh-TW": "街樂果凍", "ja": "マーケットゼリー", "ko": "바자 젤리",
                     "vi": "Thạch Chợ Phiên"},
}
WORKERS = 4
SOURCE: dict[str, Json] = {
    "name": "gameta.gg",
    "url": "https://gameta.gg/petit-planet/zh-hans/",
    "note": "Unofficial fan wiki; the game and its assets belong to their owners.",
}

class _Literal:
    """Reads the object literals of the site's data chunks: quoted or bare keys, template strings,
    ``!0``/``!1``, numbers and ``JSON.parse(`...`)``. Nothing in them is executed."""

    _SPACE = re.compile(r"\s*")
    _KEY = re.compile(r"[A-Za-z_$][\w$]*|\d+(?:[eE]\d+)?")
    _NUMBER = re.compile(r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
    _WORDS: dict[str, Json] = {"!0": True, "!1": False, "null": None, "void 0": None, "true": True, "false": False}
    _ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}

    def __init__(self, text: str, at: int = 0):
        self.text, self.at = text, at

    def _peek(self) -> str:
        match = self._SPACE.match(self.text, self.at)
        self.at = match.end() if match else self.at
        return self.text[self.at:self.at + 1]

    def _take(self, expected: str) -> None:
        if self._peek() != expected:
            raise ValueError(f"expected {expected!r} at {self.at}: {self.text[self.at:self.at + 40]!r}")
        self.at += 1

    def _string(self) -> str:
        quote, out = self._peek(), list[str]()
        self.at += 1
        while (char := self.text[self.at:self.at + 1]) != quote:
            if not char or (quote == "`" and self.text.startswith("${", self.at)):
                raise ValueError(f"unsupported string at {self.at}")
            self.at += 1
            if char == "\\":
                char = self.text[self.at]
                self.at += 1
                if char in "ux":
                    digits = 4 if char == "u" else 2
                    char = chr(int(self.text[self.at:self.at + digits], 16))
                    self.at += digits
                else:
                    char = self._ESCAPES.get(char, char)
            out.append(char)
        self.at += 1
        return "".join(out)

    def value(self) -> Json:
        char = self._peek()
        if char == "{":
            return self._object()
        if char == "[":
            return self._array()
        if char and char in "`\"'":
            return self._string()
        if self.text.startswith("JSON.parse(", self.at):
            self.at += len("JSON.parse(")
            parsed = _Literal(self._string()).value()
            self._take(")")
            return parsed
        for word, result in self._WORDS.items():
            if self.text.startswith(word, self.at):
                self.at += len(word)
                return result
        if number := self._NUMBER.match(self.text, self.at):
            self.at = number.end()
            amount = float(number.group())
            return int(amount) if amount.is_integer() else amount
        raise ValueError(f"unsupported value at {self.at}: {self.text[self.at:self.at + 40]!r}")

    def _array(self) -> list[Json]:
        out: list[Json] = []
        self._take("[")
        while self._peek() != "]":
            out.append(self.value())
            if self._peek() == ",":
                self.at += 1
        self.at += 1
        return out

    def _object(self) -> dict[str, Json]:
        out: dict[str, Json] = {}
        self._take("{")
        while self._peek() != "}":
            if self._peek() in "`\"'":
                key = self._string()
            elif match := self._KEY.match(self.text, self.at):
                self.at, key = match.end(), match.group()
            else:
                raise ValueError(f"unsupported key at {self.at}: {self.text[self.at:self.at + 40]!r}")
            self._take(":")
            out[key] = self.value()
            if self._peek() == ",":
                self.at += 1
        self.at += 1
        return out


def parse_chunk(source: str) -> dict[str, Json]:
    """The object a data chunk exports (``var e={...};export{e as default}``)."""
    if not (start := re.search(r"\bvar \w+=(?=\{)", source)):
        raise ValueError("no object literal in the data chunk")
    return obj(_Literal(source, start.end()).value())


# The site's data is untyped: these check a value's kind where it is read.
def obj(value: Json) -> dict[str, Json]:
    if not isinstance(value, dict):
        raise ValueError(f"expected an object, got {str(value)[:60]!r}")
    return value


def rows(value: Json) -> list[dict[str, Json]]:
    if not isinstance(value, list):
        raise ValueError(f"expected a list, got {str(value)[:60]!r}")
    return [obj(entry) for entry in value]


def text(value: Json) -> str:
    return value.strip() if isinstance(value, str) else ""


def _plain(markup: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]*>", " ", markup))).strip()


def _main_part(page: str) -> str:
    return page[page.index("<main"):]


def _facts(main: str) -> list[tuple[str, str]]:
    """The label/value rows at the top of a page, in the order every language shows them."""
    return [(_plain(key), _plain(value)) for key, value in re.findall(
        r'<span class="fk">(.*?)</span>\s*<span class="fv"[^>]*>(.*?)</span>\s*</div>', main, re.S)]


def _ways(main: str) -> list[str]:
    return [str(block) for block in re.findall(r'<div class="wayr">(.*?)(?=<div class="wayr">|</section>)', main, re.S)]


def _spans(block: str) -> list[str]:
    """The texts of the innermost spans; a way's first one is its title."""
    return [plain for span in re.findall(r"<span[^>]*>(?:(?!<span).)*?</span>", block, re.S) if (plain := _plain(span))]


def _number(value: str) -> int | None:
    match = re.match(r"([\d,]+)", value)
    return int(match.group(1).replace(",", "")) if match else None


def _split(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


@dataclass(frozen=True)
class FurniturePage:
    """What a piece's own page adds to the list."""

    sub: str
    size: tuple[float, float] | None
    materials: list[str]
    set: str
    sell: int | None
    glenn: int | None  # price at Glenn's shop
    craft: dict[str, int]
    sources: list[str]  # other ways to get it, in page order


def parse_furniture_page(page: str) -> FurniturePage:
    main = _main_part(page)
    facts = dict(_facts(main))
    size = re.search(r"([\d.]+)\s*×\s*([\d.]+)", facts.get("尺寸", ""))
    craft: dict[str, int] = {}
    glenn: int | None = None
    sources: list[str] = []
    for block in _ways(main):
        title, *rest = _spans(block) or [""]
        if title == CRAFT:
            for material in re.findall(r'<span class="fu-mat">(.*?)</span>', block, re.S):
                name, _, count = _plain(material).rpartition("×")
                craft[name.strip()] = int(count)
        elif title.startswith(GLENN):
            glenn = next((price for span in rest if (price := _number(span)) is not None), None)
        elif title:
            sources.append(title)
    return FurniturePage(
        sub=facts.get("种类", "").partition("·")[2].strip(),
        size=(float(size.group(1)), float(size.group(2))) if size else None,
        materials=_split(facts.get("材料", "")),
        set=facts.get("套组", ""),
        sell=_number(facts.get("售价", "")),
        glenn=glenn,
        craft=craft,
        sources=sources,
    )


def furniture_page(slug: str, locale: str = "zh") -> str:
    prefix = LOCALE_CONFIG[locale]["prefix"]
    return fetch(f"{prefix}furniture/{slug}/", f"{locale}-furniture/{slug}.html", delay=0.2)


def furniture_pages(slugs: Iterable[str]) -> dict[str, FurniturePage]:
    with ThreadPoolExecutor(WORKERS) as pool:
        listed = list(slugs)
        return dict(zip(listed, pool.map(lambda slug: parse_furniture_page(furniture_page(slug)), listed)))


def chunk(chunks: dict[str, str], name: str, locale: str = "zh") -> dict[str, Json]:
    path = chunks[f"{LOCALE_CONFIG[locale]['chunk_folder']}{name}"]
    return parse_chunk(fetch(f"_nuxt/{path}", f"js/{path}"))


class Ids:
    """Game item ids by Chinese name. When items share one, ``prefer`` decides, or else the lowest
    id: the higher ones are gift boxes and cards named after the item."""

    def __init__(self, names: dict[str, str]):
        self._by_name: dict[str, list[int]] = {}
        for item, name in names.items():
            self._by_name.setdefault(name, []).append(int(item))
        self.missing: set[str] = set()

    def find(self, name: str, prefer: Json = None) -> int | None:
        found = self._by_name.get(name, [])
        if isinstance(prefer, int) and prefer in found:
            return prefer
        if not found:
            self.missing.add(name)
            return None
        return min(found)


class Labels:
    """The Chinese labels the catalog uses, with the same label in the other languages."""

    def __init__(self) -> None:
        self.texts: dict[str, dict[str, str]] = {locale: {} for locale in TARGET_LOCALES}

    def pair(self, locale: str, chinese: Iterable[str], other: Iterable[str]) -> None:
        """Two pages of one item list their labels in the same order; a pair of a different
        length means they do not, and is left out."""
        ours, theirs = list(chinese), list(other)
        if len(ours) == len(theirs):
            for label, translated in zip(ours, theirs):
                if label and translated:
                    self.texts[locale].setdefault(label, translated)

    def missing(self, wanted: Iterable[str]) -> dict[str, list[str]]:
        labels = sorted(set(wanted))
        return {locale: gaps for locale, texts in self.texts.items() if (gaps := [x for x in labels if x not in texts])}


def _drop_empty(item: dict[str, Json]) -> dict[str, Json]:
    """``item`` without its empty fields; a 0 is a value and stays (``0 == False``)."""
    return {key: value for key, value in item.items() if value is not False and value not in (None, "", [], {})}


def build_furniture(chunks: dict[str, str], ids: Ids) -> tuple[dict[str, Json], dict[str, FurniturePage]]:
    listing = chunk(chunks, "furniture")
    kinds = rows(listing["kinds"])
    order = obj(chunk(chunks, "omni-furn")["id"])
    pages = furniture_pages(text(piece["slug"]) for kind in kinds for piece in rows(kind["list"]))
    items: list[dict[str, Json]] = []
    materials: dict[int, Json] = {}  # the names of the numbered ones, for the app
    for kind in kinds:
        for piece in rows(kind["list"]):
            slug, name = text(piece["slug"]), text(piece["name"])
            page, item = pages[slug], ids.find(name, order.get(slug))
            if item is None:
                continue
            # A material too new to have an id keeps its name, so the piece still shows as craftable.
            craft: dict[str, Json] = {}
            for material, count in page.craft.items():
                if (found := ids.find(material)) is not None:
                    materials[found] = material
                craft[material if found is None else str(found)] = count
            items.append(_drop_empty({
                "id": item, "name": name, "kind": text(kind["slug"]), "sub": page.sub,
                "quality": QUALITIES[text(piece["tag"])], "size": [int(side) if side.is_integer() else side for side in page.size] if page.size else None,
                "colors": piece["colors"], "materials": list(page.materials), "set": page.set,
                "dye": bool(piece["dye"]), "sell": page.sell, "glenn": page.glenn, "craft": craft,
                "sources": list(page.sources),
            }))
    catalog: dict[str, Json] = {
        "source": SOURCE,
        "kinds": {text(kind["slug"]): {"name": text(kind["name"]), "group": text(kind["group"])} for kind in kinds},
        "sets": [text(entry["name"]) for entry in rows(chunk(chunks, "fsets")["list"])],
        "materials": {str(material): materials[material] for material in sorted(materials)},
        "items": [*sorted(items, key=_item_id)],
    }
    return catalog, pages


def _item_id(item: dict[str, Json]) -> int:
    value = item["id"]
    return value if isinstance(value, int) else 0


def _tokens(value: Json) -> list[str]:
    return [part.strip() for part in text(value).split("·") if part.strip()]


def build_clothing(chunks: dict[str, str], colors: set[str]) -> dict[str, Json]:
    listing = chunk(chunks, "clothes")
    items: list[dict[str, Json]] = []
    for card in rows(listing["cards"]):
        look, where = _tokens(card["look"]), obj(card["where"])
        price, currency, source = _number(text(where.get("price"))), text(where.get("cur")), text(where.get("text"))
        at_glenn = source.startswith(GLENN) and currency == "Dough"
        if currency not in CURRENCIES:
            price = None  # an event shop's price in a currency the site does not name says nothing
        items.append(_drop_empty({
            "id": card["id"], "name": text(card["name"]), "kind": text(card["tabSlug"]),
            "quality": QUALITIES[text(card["tag"])], "styles": [*_tokens(card["style"])],
            "colors": [part for part in look if part in colors], "materials": [part for part in look if part not in colors],
            "set": text(card["set"]), "glenn": price if at_glenn else None,
            "price": None if at_glenn else price,
            "currency": CURRENCIES[currency]["zh"] if price is not None and not at_glenn else None,
            "sources": [RENAMED.get(source, source)] if source and not at_glenn else [],
        }))
    return {
        "source": SOURCE,
        "kinds": {text(tab["slug"]): {"name": text(tab["name"])} for tab in rows(listing["tabs"])},
        "sets": [text(entry["name"]) for group in rows(chunk(chunks, "outfits")["groups"]) for entry in rows(group["sets"])],
        "items": [*sorted(items, key=_item_id)],
    }


def _names(value: Json, key: str = "name") -> list[str]:
    return [text(entry[key]) for entry in rows(value)]


def build_labels(chunks: dict[str, str], pages: dict[str, FurniturePage]) -> Labels:
    labels = Labels()
    # Only pages carry the sub-kinds, materials and sources. Read just enough of them in the
    # other languages to see each label once.
    wanted = {label for page in pages.values() for label in (page.sub, *page.materials, *page.sources) if label}
    chosen: list[str] = []
    while wanted:
        slug = max(pages, key=lambda slug: len(wanted & {pages[slug].sub, *pages[slug].materials, *pages[slug].sources}))
        wanted -= {pages[slug].sub, *pages[slug].materials, *pages[slug].sources}
        chosen.append(slug)
    print(f"{len(chosen)} pages cover every label")
    for locale in TARGET_LOCALES:
        ours, theirs = chunk(chunks, "furniture"), chunk(chunks, "furniture", locale)
        labels.pair(locale, _names(ours["groups"]), _names(theirs["groups"]))
        labels.pair(locale, _names(ours["colors"]), _names(theirs["colors"]))
        for name, key in (("furniture", "kinds"), ("clothes", "tabs"), ("fsets", "list")):
            here = {text(entry["slug"]): text(entry["name"]) for entry in rows(chunk(chunks, name)[key])}
            there = {text(entry["slug"]): text(entry["name"]) for entry in rows(chunk(chunks, name, locale)[key])}
            labels.pair(locale, here.values(), [there.get(slug, "") for slug in here])
        outfits, others = (
            {text(entry["slug"]): text(entry["name"]) for group in rows(source["groups"]) for entry in rows(group["sets"])}
            for source in (chunk(chunks, "outfits"), chunk(chunks, "outfits", locale)))
        labels.pair(locale, outfits.values(), [others.get(slug, "") for slug in outfits])
        cards = {str(card["id"]): card for card in rows(chunk(chunks, "clothes", locale)["cards"])}
        for card in rows(chunk(chunks, "clothes")["cards"]):
            if other := cards.get(str(card["id"])):
                for key in ("style", "look"):
                    labels.pair(locale, _tokens(card[key]), _tokens(other[key]))
                labels.pair(locale, [text(obj(card["where"]).get("text"))], [text(obj(other["where"]).get("text"))])
                labels.pair(locale, [text(card["name"])], [text(other["name"])])
        with ThreadPoolExecutor(WORKERS) as pool:
            translated = dict(zip(chosen, pool.map(lambda slug: furniture_page(slug, locale), chosen)))
        for slug in chosen:
            here, there = _main_part(furniture_page(slug)), _main_part(translated[slug])
            for (key, value), (_, other) in zip(_facts(here), _facts(there)):
                if key == "种类":
                    labels.pair(locale, [value.partition("·")[2].strip()], [other.partition("·")[2].strip()])
                elif key == "材料":
                    labels.pair(locale, _split(value), _split(other))
            labels.pair(locale, [(_spans(block) or [""])[0] for block in _ways(here)],
                        [(_spans(block) or [""])[0] for block in _ways(there)])
        texts = labels.texts[locale]
        for old, new in RENAMED.items():
            texts.setdefault(new, texts[old])
        for words in CURRENCIES.values():
            texts[words["zh"]] = words[locale]
    return labels


def catalog_labels(names: dict[str, str], *catalogs: dict[str, Json]) -> set[str]:
    """Every Chinese label the catalogs show, and the few item names the project has no translation
    of (tool looks, skin tones): ``names`` are the items that have one, by id."""
    found: set[str] = set()
    for catalog in catalogs:
        kinds = obj(catalog["kinds"])
        found |= {text(value) for kind in kinds.values() for value in obj(kind).values()}
        for item in rows(catalog["items"]):
            if str(item["id"]) not in names:
                found.add(text(item["name"]))
            for key in ("sub", "set", "currency"):
                found.add(text(item.get(key)))
            for key in ("colors", "materials", "styles", "sources"):
                values = item.get(key)
                found |= {text(value) for value in values} if isinstance(values, list) else set()
    return found - {""}


def write_catalog(path: Path, catalog: dict[str, Json]) -> None:
    """One item a line, so a game update shows as the lines that changed."""
    def dump(value: Json) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    head = ",\n".join(f"  {dump(key)}: {dump(value)}" for key, value in catalog.items() if key != "items")
    lines = ",\n".join(f"    {dump(item)}" for item in rows(catalog["items"]))
    path.write_text(f'{{\n{head},\n  "items": [\n{lines}\n  ]\n}}\n', encoding="utf-8", newline="\n")


def main() -> None:
    chunks = chunk_index()
    names: dict[str, str] = {
        item: str(name) for item, name in obj(json.loads(ITEM_NAMES.read_text(encoding="utf-8"))).items()}
    ids = Ids(names)
    furniture, pages = build_furniture(chunks, ids)
    colors = set(_names(chunk(chunks, "furniture")["colors"]))
    clothing = build_clothing(chunks, colors)
    write_catalog(HANDBOOK / "furniture.json", furniture)
    write_catalog(HANDBOOK / "clothing.json", clothing)
    print(f"furniture {len(rows(furniture['items']))}, clothing {len(rows(clothing['items']))}")
    if ids.missing:
        print(f"no item id for {'、'.join(sorted(ids.missing))}: such furniture is left out, such materials keep their name")

    used = catalog_labels(names, furniture, clothing)
    labels = build_labels(chunks, pages)
    packs = {locale: {label: texts[label] for label in sorted(used) if label in texts} for locale, texts in labels.texts.items()}
    (LOCALES_OUT / "living.json").write_text(
        json.dumps({"source": SOURCE["url"], "labels": packs}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    for locale, gaps in labels.missing(used).items():
        print(f"{locale}: {len(gaps)} labels without a translation: {'、'.join(gaps[:20])}")


if __name__ == "__main__":
    main()

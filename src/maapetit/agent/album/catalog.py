"""Which exact labels may occur in an album tab. Only used to avoid keeping unnecessary cell images."""

from __future__ import annotations

from functools import cache
import json

from maapetit.agent.shared.item_lists import LIVING_SECTIONS, living_names
from maapetit.agent.shared.materials import DATA, load_materials

_CATEGORIES = {"fish": "aquatic", "land": "terrestrial", "star": "coastal", "crop": "crop", "flower": "flower"}


@cache
def listed_names(tab: str) -> frozenset[str]:
    section = tab.partition("-")[0]
    if section in LIVING_SECTIONS:
        names = living_names(section)
        # Face colours have inventory labels, but no page in the album. Keep a crop if OCR reads one.
        if section == "clothing":
            return frozenset(name for name in names if not name.startswith("肤色 #"))
        return names
    if tab == "dishes":
        recipes = json.loads((DATA / "cuisine_recipes.json").read_bytes())
        return frozenset(recipe["name"] for recipe in recipes)
    category = _CATEGORIES[tab]
    return frozenset(item.name for item in load_materials().values() if item.category == category)

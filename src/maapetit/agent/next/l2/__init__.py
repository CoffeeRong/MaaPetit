"""L2 combinations: detections within one observation and closed-loop actions.

``Observation`` is re-exported as the opaque handle L3 passes back to L2 detections.
"""

from maapetit.agent.next.l1 import Observation

from .album import (
    ALBUM_SECTIONS,
    GROUPED_PACES,
    PLAIN_PACES,
    AlbumSection,
    AlbumStrip,
    AlbumTab,
    AlbumTitle,
    AlbumVision,
    album_items,
)
from .cooking_catalog import CATALOG_TABS, PENDING, CatalogCard, CatalogPage, CookingCatalogVision
from .cooking_inventory import (
    Cell,
    CookingInventoryVision,
    DetectionFailed,
    PageCells,
    RankMatcher,
    StaleBudget,
)
from .cooking_free import FreeCookingVision, ResultPage, TraySlot
from .cooking_picker import IngredientPicker
from .cooking_resources import IngredientPictures, dish_icons, ingredient_pictures
from .cooking_stove import Batch, CookingStoveVision, Quantity

__all__ = [
    "ALBUM_SECTIONS", "CATALOG_TABS", "GROUPED_PACES", "PENDING", "PLAIN_PACES", "AlbumSection", "AlbumStrip",
    "AlbumTab", "AlbumTitle", "AlbumVision", "Batch", "CatalogCard", "CatalogPage", "Cell", "CookingCatalogVision",
    "CookingInventoryVision", "CookingStoveVision", "DetectionFailed", "FreeCookingVision", "IngredientPicker",
    "IngredientPictures", "Observation", "PageCells", "Quantity", "RankMatcher", "ResultPage", "StaleBudget",
    "TraySlot", "album_items", "dish_icons", "ingredient_pictures",
]

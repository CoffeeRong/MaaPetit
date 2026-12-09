# Planning Workbenches

The **Petit Planet · Quick Assist** panel on the right includes three offline planning workbenches. All calculators run locally without touching the game client, and your collection progress and solver preferences persist across updates.

## Crop & Compost Workbench

Open **Crop & Compost Workbench** from the Quick Assist card (or click the **Glenn's Market** countdown bar to jump directly to the market tab). It contains four tabs:

![Crop & Compost Workbench: 68 Radiant King mutations and pity tracker](../../../images/crop-workbench.png)

- **Formations & Radiant Kings**:
  - Covers all **17 crops** and **68 Radiant King mutations** (4 variants per crop, including **17 rare material variants**).
  - Visualizes the 4 core planting formations: `Giant (Monoculture)`, `Alien (Mixed + Anti-Pest)`, `2x2 Dream King` (unlocked at Lv. 6), and `Radiant King Inducer` (unlocked at Lv. 12).
  - Simulates the 6 adjacent `3x3` surrounding color tags (up to 8 neighbor tiles), shows each variant's share within the Radiant pool, and tracks the 5-step **Normal Dream King Streak** pity counter (`0` to `4` consecutive normal Dream Kings, reaching a guaranteed `100%` Radiant King on the 5th). Clicking any flower inducer chip opens its breeding tree in the Flower Hybrid Workbench.
- **Compost N-P-K**:
  - Calculates hidden Nitrogen (`N >= 8` for Superior), Phosphorus (`P >= 6` for Fast-Grow), and Potassium (`K >= 2` required) thresholds alongside total quantity points across all **12 planting levels** (`Lv. 1` to `Lv. 12`).
  - Offers one-click **Low-Cost Fertilizer Presets** (such as zero-rare normal crop + weed combos or withered-seedling fills) and shows the actual yield, fermentation time, and overflow points.

![Compost N-P-K calculator and recommended presets](../../../images/crop-fertilizer.png)

- **Market Profit**:
  - Synced to **Glenn's Market** `12:00` and `20:00` server-time price refreshes across all 14 market crops.
  - Enter crops to sell, units sold today (daily cap `200`), and home vs. friend/Bazaar board price ratios to compute optimal `Home + Visit` dispatch splits, extra gain over home-only sales, Dream King base pricing, and `50%` off-period harvest penalty warnings.
- **Index & Lv.1-12**:
  - Tracks local collection progress across all **153 crop fruit entries** (including all 68 Radiant Kings) and lists upgrade requirements and compost bag caps for **Planting Levels 1-12**.

## Flower Hybrid Workbench

Open **Flower Hybrid Workbench** to plan breeding across all **13 flower families** (**6** standard, **6** Starsea, and **1** seasonal family, spanning 17 top-level recipe groups):

![Flower Hybrid Workbench: dual-constraint layout solver](../../../images/flower-workbench.png)

- **Recipes & Lookup**:
  - Select any family and target color to inspect its multi-generation breeding tree, single-step parent formulas, byproduct colors, and friend/Neighbor watering bonus multipliers.
  - Check **Unlockable in One Step Now** to reverse-search new hybrid colors you can breed immediately from colors marked as owned.
- **Dual-Constraint Solver**:
  - Solves layouts under two space modes: **Open Ground (Count-First)** (compact footprint with a 1-tile open-grass margin reminder) and **Custom Terrain** (paintable obstacles for rivers, cliffs, or paths, switchable between `Open Grass Edge` and `Walled Edge`, plus a manual plant brush).
  - Supports adjustable plant upper limits from **`4` to `300` plants** (default cap `50`, saved automatically) with direct numeric entry, `Set A / B Counts`, `Auto Split Total`, and `Fill Space`.
  - Toggle **Strictly forbid byproduct self-crosses** to eliminate same-color parent interference, view blocked-plant warnings (plants lacking an empty orthogonal neighbor), and compare next-day target bud probability distributions.
- **Collection**:
  - Locally tracks unlocked base seeds and hybrid colors across all 13 flower families.

## Cooking Recipe Workbench

Open **Cooking Recipe Workbench** to search and match all **165 cooking recipes** in *Petit Planet* (**44** Simple, **43** Signature, **32** Banquet, **9** Free Cook, **25** Secret, **8** Miracle Feast, and **4** Mystery dishes):

![Cooking Recipe Workbench: all 165 dishes](../../../images/cooking-workbench.png)

- **Recipes & Buffs**:
  - Search by dish name, ingredient, buff, tag, Neighbor, or quest source, and filter across **4** appliances, **7** recipe categories (with live counts), quality tiers, and **8** buff groups (*Fishing Power*, *Light Stealth*, *Mighty Chop*, *Mighty Sow*, *Swift Tilling*, *Spreading Joy*, *Mysterious Flavor*, and stamina-only dishes).
  - Toggle **Normal Ingredients Only** (ideal for AFK fishing rations) or **Unowned Only**, sort by stamina, stamina-per-item efficiency, or base **Dough** price, and check exact buff trigger rates (`40%`, `100%`, etc.) on each card.
- **Pantry Matcher**:
  - Uses a wide two-column layout: pick ingredients or categories you have on the left and inspect cookable dishes live on the right.
  - Infers parent ingredient tags automatically (for example, *Sea Fish* satisfies *Fish* and *Savory*; *Blueberry* satisfies *Blue Fruit*, *Fruit*, and *Veggie*), provides four quick presets (*Fishing Loop*, *Beachcombing Loop*, *Fish + Common Crops*, and *Basic Farm Crops*), filters by `Normal Only (No Purple/Gold)` / `Up to Superior (Purple)` / `Any Quality`, and highlights **Missing Just 1 Ingredient** recipes.

![Pantry Matcher: wide two-column real-time recipe matching](../../../images/cooking-pantry.png)

- **Collection**:
  - Tracks unlocked dishes by category and appliance, including a one-click **Select All Basic Recipes** helper stored locally.

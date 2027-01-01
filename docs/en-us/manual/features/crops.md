# Crop & Compost Workbench

Open **Crop & Compost Workbench** from the Quick Assist card (or click the **Today's Greenmarket** countdown bar to jump directly to the market tab). It contains four tabs:

- **Crop Index**: Browse all 17 crops as illustrated cards, search, filter by collection status, and switch between grid and list. The header shows progress across **153 fruit forms**, including 68 Radiant Kings. Open the count for a breakdown by crop. **All entries** includes crops hidden by filters. Use **All forms** beside search to mark individual fruit forms. Left-click to select all forms of a crop or right-click to clear them. Click the same control again to undo. **Planting Lv.** shows the requirements and compost bag caps for levels 1–12 and lets you set the current level. Open a crop to inspect seeds, seasons, growth stages, harvest rounds, and fruit counts, follow the three-step Dream King diagram, and mark normal fruit and Dream Kings as collected. Hover over a seed bag or crop icon in the same-crop, mixed-crop, or transplanting diagram to see its name. Growth stages are not days. **Dishes You Can Cook** matches recipes using the crop directly or through an ingredient category; click a dish icon to open its cooking detail. The Radiant probability shortcut returns to the existing planner.

![Crop & Compost Workbench: 68 Radiant King mutations and pity tracker](../../../images/crop-workbench-en.png)

- **Formations & Radiant Kings**:
  - Covers all **17 crops** and **68 Radiant King mutations** (4 variants per crop, including **17 rare material variants**).
  - Visualizes the 4 empirically verified planting formations: `Giant (Monoculture)` (with exact pest thresholds: 1-day `same ≥ 5`, 2-day `same ≥ 3`), `Alien (Mixed + Anti-Pest)` (alternating rows / 4-crop 2×2 instead of the debunked 2-crop checkerboard), `2×2 Dream King` (independent `2+1` using 3 tilled plots + empty/non-plantable 4th tile with no same-day parent sharing, unlocked at Lv. 6), and `Radiant King Inducer` (empty 4th tile + 5 inducing flower slots covering threshold-6 Yellow Mist Carrot/Garlic, unlocked at Lv. 12).
  - Simulate six color tags across the eight neighboring tiles. Click a flower to open its breeding tree in the Flower Hybrid Workbench.
  - **Radiant pity** has five tiers based on consecutive normal Dream Kings. After four in a row, the next King is guaranteed to be Radiant. Variant weights still determine which one you get. Failed attempts do not count.
  - **Share Within Radiant Pool** gives the chance of a variant once a King is Radiant. **Chance the next King is this variant** multiplies that share by the current Radiant chance. For example, a 30% share and a 10% Radiant chance give a 3% chance that the next King is this variant. Both figures exclude the base King formation chance (4% unfertilized / 8% with Superior Fertilizer).
- **Compost N-P-K**:
  - Calculates hidden Nitrogen (`N >= 8` for Superior), Phosphorus (`P >= 6` for Fast-Grow), and Potassium (`K >= 2` required) thresholds alongside total quantity points across all **12 planting levels** (`Lv. 1` to `Lv. 12`), with key fertilizer pitfalls (Superior is the only way to double King rate from 4% to 8%; Prolific adds 0 quality/King bonus; Fast-Grow locks 2-day quality score at `2000`, halving King rate back to 4%).
  - Offers one-click **Low-Cost Fertilizer Presets** that stay within the single-batch `50`-item input cap (such as zero-rare normal crop + weed combos, resin low-count fills, or withered-seedling blends) and shows the item count, actual yield, fermentation time, and overflow points.

![Compost N-P-K calculator and recommended presets](../../../images/crop-fertilizer-en.png)

**Fertilizer timer**. Select **Fertilizer reminder** in Resident Assist on the desktop and enable Resident Assist (default `F9`). With the game in the foreground, click Start Mixing with the mouse. Once the panel closes, the fertilizer tab shows the yield, time left and expected finish. For example, 17 ingredients yielding 50 bags take 13 hours and 20 minutes. A new batch replaces the previous timer across all accounts. Cancelling the timer only clears the local reminder.

Enable automatic delivery and configure recipients in [Notifications](../notifications.md). Turning off Resident Assist or running other tasks keeps the timer running. If the batch finishes while the app is closed or the computer is asleep, the host sends one reminder on return. Deselecting **Fertilizer reminder** keeps the timer visible. Batches that finish while this option is off stay silent even after you enable it again.

- **Market Profit**:
  - Synced to **Today's Greenmarket** `12:00` and `20:00` server-time price refreshes across all 14 market crops.
  - Enter crops to sell, units sold today (daily cap `200`), and home vs. friend/Bazaar board price ratios to compute optimal `Home + Visit` dispatch splits, extra gain over home-only sales, Dream King base pricing, and `50%` off-period harvest penalty warnings.

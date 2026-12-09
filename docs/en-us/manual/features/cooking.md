# Auto-Cooking

**Auto-Cooking** batch-cooks a selected dish at any stove while letting you choose the maximum ingredient quality allowed for the run.

## Starting a Batch Run

1. Open **Add Task -> Fishing & Cooking** and add **Auto-Cooking** to your current tab.
2. Expand the task options to configure **Ingredient Quality Range** and **Max Cooking Rounds**:
   - **Ingredient Quality Range**: `Blue & Below (Default)`, `Purple & Below`, or `Gold & Below`
   - **Max Cooking Rounds**: `Unlimited (stop when out of mats or quality exceeds limit)` (default), or `5`, `10`, `20`, `50` rounds
3. Inside *Petit Planet*, interact with a stove to open the cooking screen and click the recipe you want to make.
4. Check **Auto-Cooking** in MaaPetit and click **Start Tasks** (default hotkey `F10`).

## Continuous Cooking Flow

- **Leaves the quantity slider untouched**: MaaPetit cooks one round at a time without dragging the bottom quantity bar, so it cleanly finishes leftover stacks even when fewer than 5 portions remain.
- **Fast cutscene & settlement skipping**: After each round starts, the agent skips the cooking animation, clears the dish and mastery summary screen, closes the *Item Obtained* popup, and returns to the recipe screen for the next round.

## Ingredient Quality Range & Confirmation Handling

Game stoves automatically fill ingredient slots with higher-rarity items once lower-rarity stacks run dry. Auto-Cooking enforces your chosen quality cap on every round:

1. **Two-Frame Slot Quality Verification**: Before clicking *Start Cooking*, MaaPetit samples the quality background color of every active ingredient slot on the right across two consecutive frames. If any slot exceeds your chosen quality cap—or shows an ambiguous/occluded background—the task halts immediately without starting the stove.
2. **High-Quality Confirmation Popup Handling**: When the game opens the *"This cooking session will use high-quality ingredients. Confirm?"* dialog:
   - Under **Blue & Below (Default)**, MaaPetit immediately clicks **Cancel** and stops safely (also catching mixed stacks in multi-portion batches).
   - Under **Purple & Below** or **Gold & Below**, MaaPetit automatically clicks **Start Cooking** inside the popup to continue cooking.

> [!NOTE]
> Under **Purple & Below**, if you manually raise the in-game batch slider above 1x and a purple stack has fewer items left than the batch size, the stove may pull gold items into that final batch using the same confirmation dialog. Keep the slider at 1x (default) or leave spare purple stock if you want to keep gold items untouched.

> [!TIP]
> Looking for high-stamina dishes that require zero rare ingredients for AFK fishing? Open **Cooking Recipe Workbench -> Pantry Matcher**, pick the **Fishing Loop** preset, and keep **Ingredient Quality** set to `Normal Only (No Purple/Gold)`.

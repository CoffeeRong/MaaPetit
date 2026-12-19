# Cooking Framework

This page describes the structure the cooking features (the agent tasks and the Cooking Recipe Workbench) share: a per-account cooking record, the workbench, and scanning and cooking built on the Agent layered framework (`maapetit.agent.next`). Discussion is in [#842](https://github.com/architect9331/MaaPetit/issues/842), which grew out of [#606](https://github.com/architect9331/MaaPetit/issues/606).

> [!NOTE]
> Stage 1 is implemented; see "Implementation Status" below. The rest is still a plan, and this page is updated as it lands. The new agent tasks will be in the "Experimental Tasks" group with "(Refactored)" in their names; the existing "Auto-Cooking" and "Recipe discovery and hints" tasks stay unchanged.

## Motivation

- **Recognition is written more than once**: Auto-Cooking reads the screen with `cooking_vision.py`, recipe discovery with `recipe_vision.py` and `recipe_survey.py`; screen navigation and popup handling are written separately in `action/cooking.py` and `action/recipe_explore.py`.
- **Records cannot see each other**: recipe discovery stores cooked dishes in `config/recipe_history/`, the workbench "Collection" checkmarks live in browser local storage, and the workbench ingredient customizations live in `config/cuisine-custom.json`. Inventory has nowhere to be saved.
- **Data is scattered**: materials, prices, and cooking tags are in `material_prices.json`; recipes, slot candidates, unlock conditions, and tag rules are in `cuisine_recipes.json`, `cuisine_slot_items.json`, `cuisine_unlocks.json`, and `cooking_ingredients.json`, and recipes refer to each other by Chinese name. Slot candidates and unlock levels are also stored by ID in the client handbook `cookingDetails.json`, and the material table is missing 杏鲍菇 (King Oyster Mushroom), which slots use.
- **Ingredient choice is limited to quality**: Auto-Cooking only has "Ingredient Quality Range". It cannot be told which material to use.

## Goals

- The cooking features share one set of recognition, actions, data, and account records.
- A game update only changes data; a new feature is added in one place without changing the framework.
- Published task entries and option keys (`AutoCook_MaxQuality` and others) stay the same, and the default behavior does not change after an upgrade.
- Only screen recognition and simulated keyboard and mouse input are used, as required by the [Permanent Non-Goals](non-goals.md).

## Implementation Status

| Stage | Content | Status |
| --- | --- | --- |
| 1 | Game catalog: consistency tests and the read-only `cuisine_catalog.py` | Implemented |
| 2 | Account record | Planned |
| 3 | Recipe states in the workbench, with "Collection" and the Pantry Matcher merged in | Planned |
| 4 | Scanning the inventory, recipe states, and proficiency | Planned |
| 5 | Auto-Cooking (Refactored) | Planned |

## Features

### Scan Cooking Inventory (Refactored)

Reads the type, stars, and count of each ingredient from the All list of Free Cook, page by page, and writes them to the current account's cooking record. It never selects ingredients or cooks. It can be started from **Scan inventory** on the workbench Inventory tab.

- **Counting by position**: each stack is numbered by its row and column in the whole list. A stack shown on two overlapping pages counts once, and two stacks that look alike (same ingredient, stars, and quality) count twice. When two pages read one stack differently, the larger reading is not taken; the stack is recorded as not fully read.
- **Joining pages**: after a page down, the scan tries every number of rows the new page may have moved and keeps only the offsets both kinds of evidence allow: stacks whole on both pages agree one by one (background, stars, name), and the distance converted from the thumb's move agrees too. A page is joined only when one offset is left. The thumb's conversion starts from a value measured on recordings and is calibrated against the pages joined so far. With none or several left, the walk ends there and the scan is marked partial instead of guessing.
- **Page size**: one page down moves less than the span of whole stacks minus one row, so two neighboring pages always share a row that is whole on both, which is what joins them. The scrollbar drag aims half a row short of that limit.
- **Ends of the list**: the first page must show the first row whole where the list starts, or a row at the top may have been missed. The end is the thumb at the bottom of its track, or, for a list without a scrollbar, a screen that shows the list ends (no track, a blank row below the last stacks, blank space right of the last stack). A list without a scrollbar that does not show its end is marked partial.
- **Writing**: a scan that covered the whole list replaces the inventory; stacks not fully read are recorded as unknown, counted neither as stock nor as zero. A partial scan is written too, marked partial, and the star levels it did not see keep their earlier counts. Only a partial scan that read no stack at all writes nothing.
- **Scrolling**: an input reported as failed may still have been sent (the wheel sends tick by tick and can fail midway), so the scan looks at the thumb before trying another method, and sends nothing more after a stop.

### Scan Cooking Recipes (Refactored)

Opens the four recipe tabs in turn, names each card from its dish picture (checking one card per tab first), reads the proficiency from the bottom of the card, and writes it to the account record. It can be started from **Sync cooking station** on the workbench Recipes tab. Unread dishes of a tab are recorded as locked only when the tab's collection count matches the dishes read. The Secret tab shows no count but lists only learned recipes, so the same applies once its end is seen and every name is read.

### Auto-Cooking (Refactored)

A new, separate task; the existing Auto-Cooking does not change and stays as the reference. "Ingredient Quality Range", the high-quality confirmation dialog, and Miracle Feast screenshots are kept.

- **What to cook**: the selected dish, or the dishes of a list (found and selected in the recipe list in turn).
- **Portions**: each dish of a list or workbench plan can have a count; each round makes up to 5 and the last is set to what is left. Dishes with 0 portions, and the selected dish, cook until the ingredients run out. The task flow has no separate portions option, so it cannot clash with the counts in the list.
- **Skipping**: dishes not learned yet or short of ingredients are skipped; dishes whose proficiency is full today can be skipped too.
- **Chosen ingredients**: a workbench plan and the task's recipe list can both choose one ingredient per slot, picked from a dropdown below each dish; slots left alone get the game's choice. The task opens the slot, switches to the ingredient's tab, takes out the game's choice with the − on its badge, and puts in enough for the round, fewest stars first, within the quality range.
- **Star tiers**: 1★ only, 2★ and below, or any. They limit only the chosen ingredients: the stock read and the stacks used stay within the tier, and so does the estimate of servings.
- **Reserve**: how many of an ingredient to leave after cooking, all stars and qualities together. In a slot with that ingredient chosen, the usable count is the smaller of the stock within the range and the total less the reserve, for both the stock check and filling; when any stack's count cannot be read, the dish is not cooked.
- **Slots the game fills**: bound by neither the star tier nor the reserve, as the agent cannot control what the game puts in.
- **Unlocking**: a plan entry can unlock its dish first (the workbench marks locked and To master dishes so by default). The dish is looked up in the recipe list first: if it can be cooked already, it is only recorded as unlocked. If it shows the explore button, one portion is cooked in Free Cook, each slot taking the stack in stock with the lowest quality and the fewest stars. The account record is written only when a result page names the dish (explored, or made for the first time), or when the recipe list shows it as cookable afterwards. Dishes missing from the list are not tried. The entry's portions are then cooked as usual. As in the old batch Free Cook, a set that also fits another dish of the same tool, slot count and an equal or higher quality tier is not used, and four-slot dishes do not fit in Free Cook and are skipped.
- **Refilling**: when cooking several portions the game refills on its own, and when stock runs short it quietly switches to another material of the same kind, which the cooking screen does not show. So with a chosen ingredient no more portions are cooked than its stock holds, and the dish stops with a reason when they would exceed it. Later rounds keep the game's remembered choice, and the slot icons are checked before every start.

### Workbench (client)

The "Cooking" page marks each dish with a state:

| State | Shown |
| --- | --- |
| Locked | Locked |
| Unlocked | The proficiency: To master, Beginner, Proficient, Skilled, or Perfect; Unlocked alone when it was not read |
| To confirm | No record, and nothing to infer it from |
| N/A | Miracle Feast, Free Cooking, and Mysterious dishes are not in the recipe list and have no unlock or proficiency |

- Without a record, a collected dish counts as unlocked and a level-unlocked dish follows the cooking level. Manual edits take precedence over scans and inference.
- The three former tabs become "Recipes", "Inventory", and "Auto-Cook": collection progress moves into the Recipes tab; the Inventory tab tints cards by ingredient quality and sorts by quality or count.
- Three old features go: the In stock filter on the Recipes tab replaces the Pantry Matcher below the Inventory tab; choosing the ingredient per slot in the Auto-Cook tab replaces choosing ingredients per slot in the recipe details (saved in `config/cuisine-custom.json`), and the old file is no longer read but not deleted; cards no longer show the material cost, stamina per coin, or price, and the only sort left is by stamina.
- The inventory can be edited by hand: change the count at each star level of one ingredient, remove one or add one. Each edit is written into the account record on its own, and the inventory source becomes manual; a scan of the whole list still replaces it, and a partial scan only updates the star levels it saw; for an ingredient edited by hand, the counts a partial scan carried over and its unread stacks are dropped.
- The Inventory tab tells three states apart: counts read in this scan; stacks not fully read in this scan (counts marked "?", and stacks whose ingredient was not recognized listed separately with their background, stars, and count); and levels outside this scan (a note when the scan did not cover the whole list, with the earlier counts of unseen star levels in grey italics and the time they were read).
- The "Collection" checkmarks are saved per account in the record, one dish per change. Checkmarks an earlier version kept in browser storage move into the current account once, the first time the workbench opens, and the device remembers which account received them; marks moved into `default.json` move again once a game account is recognized. When **Sync Collection** reads the game's current account, so before it compares and writes dishes the workbench goes back to following the game account, so it sees the same list as the workbench and the Crop Handbook. Creature, crop and flower collections stay on the device.
- **In stock** only checks whether the inventory has the ingredients, locked or not, so together with **Locked** it finds dishes that only need unlocking. Unknown stock counts neither as stock nor as none: a dish is in stock when the counts read are enough, short only when it stays short with every unknown counted as available, and left out otherwise. The Auto-Cook tab estimates portions from the counts read only.
- **Not cooked** is the union of To master and the dishes still black and white (not collected) in the in-game collection; cards carry a mark, and it can be used as a filter. Dishes without a proficiency (locked and N/A ones) follow the collection alone; while the account has no collection data, only To master counts. A dish can be obtained without cooking it, which colors its collection entry, so this is only a subset of the dishes never cooked, with rare exceptions. The rule is the pure function `uncookedReason` in `cuisineRecipeStatus.ts`.
- The Auto-Cook tab's plan is used only when started there; run from the task flow, the task uses its own options, which offer the same settings. The task's Recipe list and Reserve options (`input_type` `cooking_plan` and `cooking_reserve`) use the tab's editing components and save JSON text in the shape of the `plan` and `reserve` the tab sends, so the agent parses both the same way. When the current account's cooking record can be read, the options show the recipe states and the stock estimate too.

## Architecture

The agent side is built in layers in `maapetit.agent.next`, next to the existing code:

| Layer | What cooking puts in it |
| --- | --- |
| Assembly entries (`next/wiring`) | One module per task: registers the task with the host and, inside the callback, only constructs and injects (one L1 adapter, the L2 and L3 objects over it), then hands the L3 objects and the parameters to L4. Resources (icon atlases, templates) are opened here |
| L4 Features | The flow and strategy of the three tasks: which records a scan writes, cooking by list and portions, when to skip and stop. It receives only L3 objects and side services, never the host's context |
| L3 Macros | Reach the recipe list or Free Cook, read a list page by page, find and select a dish, swap the ingredient in a slot, cook one round of a batch, cook one portion in Free Cook |
| L2 Recognition | Recognition of each cooking screen and closed-loop actions on single controls: recipe cards and dish pictures, the ingredient list and its tabs, slots and their lists, the quantity bar, the start button, the cutscene and the result |
| L1 Basic operations | A wrapper around the existing `Runtime`: observe, click, drag, press, wait. The protocol and value types are in `l1`; the adapter's construction entry is the separate `l1/runtime_adapter.py`, which only the assembly entries may import |
| Side services | The account record (`cuisine_record.py`) |
| Domain library | The game catalog (`cuisine_catalog.py`): read-only materials, recipes, slot candidates, and unlock conditions, outside L1 to L4 |

| Cooking screen | What is read | Reused recognition |
| --- | --- | --- |
| Recipe list | Unlock state, proficiency, dish picture | `recipe_explore.py`, `recipe_vision.py` (with the dimmed cards from #812); the dish icons `cuisine_dish_icons.npz` |
| Free Cook and slot lists | Count of each material at each star level, the badges of stacks in use | `recipe_vision.py`, `recipe_inventory.py` (with #822) |
| Stove | What each slot holds and how many | `IngredientSlotInspection` in `cooking_vision.py` |
| Portions and start | Current portion count, whether Start can be clicked | `QuantityPlusButton`, `CookStartButton` |
| High-quality confirmation | Whether high-quality ingredients would be used | `HighQualityWarningHit` |
| Cutscene and result | What was cooked, Miracle Feast, daily proficiency full, backpack full | `CookingSkipController` |

Constraints:

- Each layer imports only itself and the layer below, and no layer imports the assembly entries; existing code never imports the new package, and `main.py` imports only the assembly entries. Only the assembly entries may import the L1 adapter's construction module, and the `l1` package does not re-export it; inputs L1 borrows from stable-edition action modules are kept on an exception list. `tests/test_next_layers.py` checks all of this.
- A callback constructs one L1 adapter, shared by every component of that callback. Assembly takes no screenshot, sends no input and writes no record; `tests/test_next_wiring.py` checks this with a fake L1.
- L1 decides whether an observation is still valid: each observation carries (the host's focus generation, the invalidation version of the callback's adapter). An input that may change the screen (including one with an uncertain result), a focus loss or restore, and work L1 cannot see (`invalidate`) all make earlier observations stale. Upper layers ask `is_current` and never compare the raw numbers.
- A command has one of three results: not sent, sent, or uncertain (`Command`). Only "not sent" may be retried right away; anything else is followed by a fresh observation. Held inputs such as drags also report whether the release was confirmed and whether focus was lost meanwhile.
- Features never call each other; they work together through the shared account record.
- A macro does one small step and returns its outcome (done, or failed with a reason), so a failing step is easy to find. A macro writes its preconditions down as data (for example `PREPARE_REQUIRES` before each round at the stove: no high-quality confirmation, on the cooking screen, Start enabled, daily proficiency not full). The checkpoint (`l3/checkpoint.py`) gathers evidence in that order and stops at the first one that does not hold, so evidence that cannot change the decision is never gathered. When one fails, the macro ends with a clear reason, and the flow that started it decides what that means for the task.
- A stop always propagates as `TaskStopped`: it produces no result and is never taken as a failure or the end of a list, so a half-read result is never written. L4 only logs what was already done before re-raising it. `MacroFailed` means a business failure only.
- Once Start has been clicked and an interruption leaves the result unclear, nothing is redone automatically. When something cannot be recognized, the ingredients are wrong, or the result does not match, the task stops and says why instead of guessing.
- Completion, such as reaching the end of a list or a swapped slot, needs positive evidence of the target state (for example an empty row's room at the bottom of the list), not only that the old state disappeared.
- The workbench never operates the game; it only reads and writes the data files and the account record.
- Input goes through `Runtime`, supporting 16:9 and 16:10; every wait can be interrupted by pause and stop signals.

## Data

### Account Record

- Stored in `config/cuisine/`: one file per account, `CN/<UID>.json`, using the same account keys as `config/accounts/`; `default.json` before an account is known. The client (`cuisine.rs` in `maapetit-account`) and the agent (`cuisine_record.py`) share the format and the lock file.
- Content: cooking level, recipe state (locked or unlocked) and proficiency, inventory (material ID and the count at each star level), the collected ingredients synced from the in-game collection, and the dishes collected in the handbook (`collected_recipes`; an older record without the field reads as not recorded). Each entry records its time and source (scan or manual edit).
- Changes: the inventory and the collected ingredients can be replaced as a whole; the inventory can also be changed one ingredient at a time (`inventory_items`), collected dishes are ticked one dish at a time (`collected_recipes`), and recipe states change one recipe at a time.
- An inventory scan records three more fields, written only when they say something: `unresolved` lists stacks seen but not fully read (quality, stars, count, with the material ID when the ingredient was recognized and no quality for a missed slot); `coverage` is `partial` when the scan did not cover the whole list, and then `carried` holds the earlier counts of the star levels it did not see (shaped like `items`), with `carried_at` the oldest time among them. A record without these fields is complete and fully read, which is what every record meant before they were added.
- It carries a schema version. A new optional field whose absence keeps the old meaning leaves the version as it is; changing the meaning of an existing field bumps the version and comes with a migration. The three inventory fields are of the first kind.
- When a scan cannot read the UID at the bottom right, it writes to the client's current account.

### Game Catalog

The read-only module `cuisine_catalog.py` links materials, recipes, slot candidates, and unlock conditions by ID. It does not depend on any task, so it is a domain library and imports no agent module. New cooking code reads from it; the existing data files and the readers in the old code stay as they are.

- **Slot candidates**: the existing lists are kept instead of being derived from tags. Candidates derived from tags differ from the existing lists in 291 of 405 slots (for example the King fruits and seasonal materials), so deriving them would change current behavior.
- **Consistency tests**: `tests/test_cuisine_catalog.py` checks slot candidates and unlock levels dish by dish against the client handbook. Every candidate name must map to exactly one material in the material table; a repeated material name (such as 竹子, Bamboo) in a candidate list makes the catalog fail to load. Known gaps are listed separately; today the only one is 杏鲍菇 (King Oyster Mushroom).
- **Recipe IDs**: the data has no numeric recipe IDs yet, so recipe names are used as keys for now.

## Extending

| Change | Where |
| --- | --- |
| New material, recipe, or tag in the game | The data files; rerun `scripts/build_cuisine_atlas.py` for new materials, and with `--dishes` for new dishes |
| Cooking screen changes in the game | The cooking recognition in L2 |
| New feature | A task entry in L4, registered in `main.py` |
| New compound step | A macro in L3 |
| New field in the account record | Add an optional field whose absence keeps the old meaning as it is; bump the schema version and write a migration when an existing field changes meaning |

Tests: recognition uses screenshots or synthetic frames; macros and tasks use a fake layer below and record the order and count of inputs; the stable Auto-Cooking replay cases also run against the refactored version, differing only where intended.

## Next Steps

- Inventory scan: for a short list without a scrollbar, the color threshold and the blank height of the end check (a blank row below the last stacks) are not yet checked against a real screenshot; when unsure, the scan is only marked partial.

## Related Work

- [#822](https://github.com/architect9331/MaaPetit/pull/822) (merged): better recipe scanning and ingredient recognition; the inventory scan reuses its recognition code.
- [#812](https://github.com/architect9331/MaaPetit/pull/812) (merged): recognizes dimmed cards of mastered recipes that are short of ingredients; the recipe scan recognizes them too.
- [#909](https://github.com/architect9331/MaaPetit/issues/909), [#910](https://github.com/architect9331/MaaPetit/pull/910), [#911](https://github.com/architect9331/MaaPetit/issues/911), [#912](https://github.com/architect9331/MaaPetit/pull/912), [#352](https://github.com/architect9331/MaaPetit/pull/352), [#687](https://github.com/architect9331/MaaPetit/issues/687): counting rounds, stopping on a full backpack, custom counts, cooking from a list, and skipping the cutscene are implemented in the refactored version; the stable Auto-Cooking is unchanged.
- [#817](https://github.com/architect9331/MaaPetit/pull/817) (closed, not merged): planned to remove automatic unlocking and batch Free Cook, deleting `cuisine_slot_items.json`, `cuisine_unlocks.json`, the ingredient icon set, `recipe_vision.py` and `recipe_inventory.py`. Its author closed it after #822 was merged. The refactored inventory scan, chosen ingredients and the recipe scan all use this data and these modules, so a similar removal later would first need them moved into the game catalog or the new code.
- [#717](https://github.com/architect9331/MaaPetit/pull/717): reading the in-game collection; the inventory scan uses the collected ingredients it syncs.

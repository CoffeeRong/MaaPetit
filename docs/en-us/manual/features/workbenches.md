# Planning Workbenches

The **Petit Planet · Quick Assist** panel on the right provides eight handbook workbenches for flowers, crops, cooking, Neighbors, creatures, furniture, outfits, and Starsea exploration. The expanded sidebar has a two-row, four-column launcher; when the sidebar is collapsed, use the **Petit Planet Handbooks** menu in the top bar. On Neighbor, crop, creature, furniture, outfit and Starsea cards, a bright icon means met, planted, collected or visited and a grey one means not yet; click the icon to switch (the checkmark in the card's top right corner is gone).

Handbook data and planning calculations work offline without a connected game window. Item icons reuse the existing icon cache; uncached icons may require a network connection, and unavailable images fall back to text or a symbol while the data remains readable. Switch between grid and list cards and click a card for its detail view. Press `Escape` in a detail view to return to the list, then press it again to close the workbench. Related entries can open the matching detail in another workbench, with only one workbench visible at a time.

Select the count or bar in the page header to open progress details. The crop handbook groups fruit forms by crop, the flower handbook groups colors by family, recipes are grouped by appliance and category, and islets by region. The Neighbor handbook shows how many preferences you have discovered for each Neighbor. Creatures, furniture and clothing show the same collection by category and by set. Search and filters do not change the totals.

Bars and rings use the theme accent until a collection is complete, then turn green. On narrow screens, select the count to open details. A question mark in the page header means the account record is unavailable and details cannot be opened yet. Closing the dialog preserves your filters.

In the progress dialog, use a group row or **All entries** at the top right. Left-click to select all or right-click to clear immediately. When the undo arrow appears, click the same control to reverse the change. Separate groups keep their own undo actions. Closing the dialog or switching accounts clears the undo history and keeps the saved changes. A later edit to the same item through another group replaces the previous undo. **All entries** includes items hidden by filters. Flower counts and islet chest records stay intact.

Below the filters, the left side summarizes the current results and the right side explains the icons. Crops count completed sets of forms, flowers distinguish base colors from hybrids, dishes show unlocked and perfect counts, and creatures show the filtered pool. Only listed Neighbors you have met contribute to the locked and unrecorded preference counts. Starsea counts islets with chests. A missing mark does not prove the chest is still closed. Header progress covers the entire handbook.

## Crop & Compost Workbench

[Crop & Compost Workbench](crops.md): crop index, formations and Radiant Kings, compost N-P-K and the fertilizer timer, and market profit.

## Flower Hybrid Workbench

[Flower Hybrid Workbench](flowers.md): flower index, the dual-constraint layout solver, [hair dye](flowers.md#hair-dye), and [scanning stock and placing flowers](flowers.md#scanning-stock-and-placing-flowers).

## Cooking Recipe Workbench

[Cooking Recipe Workbench](recipes.md): recipes and their status, efficiency and profit, and the **Inventory**, **Auto-Cook** and **Auto-Explore** tabs.

## Neighbor Handbook

[Neighbor Handbook](neighbors.md): profiles, gift preferences and gift tag lists, **Scan preferences**, and [gift ideas](neighbors.md#gift-ideas).

The **Preferences unlocked** total in the header includes **Loves**, **Likes**, and **Dislikes** for every Neighbor, including those you have yet to meet. The filters still count Neighbors by met status. In the dialog, a Neighbor you have met with no preferences recorded shows **? / total**. A Neighbor you have yet to meet shows **0 / total**.

Use a row for one Neighbor or **All entries** for everyone. Left-click to mark all preferences as **Discovered** and the selected Neighbors as **Met**. Right-click to mark all preferences as **Not discovered**, keeping each Neighbor’s met status unchanged. Click the same control again to restore the previous met status and each preference’s original state, including **Not recorded**.

## Creature Handbook

[Creature Handbook](creatures.md): condition search and the **Game Album** view, **Planner & Compare**, and **Sync Album**.

## Furniture and Outfits

[Furniture and Outfits](furniture-and-outfits.md): both handbooks, the **Wishlist**, **Materials** and **Auto-Craft** tabs, **Sync Album**, and **Scan Backpack**.

## Starsea Exploration

[Starsea Exploration](starsea.md): the star map, bountiful chests, and islet details.

## Local Progress & Save Warnings

The marks in the handbooks are kept for each game account in `config/marks/CN/<UID>.json`, and the desktop client and the LAN web page share them; before a game account is recognized they are in `default.json`, which the first account takes over. Marks from earlier versions were shared by all accounts. If only one account is known, they are added to it. If there are several, the handbook pages ask which account they belong to and show how many marks will be added; nothing is written until you click **Add to This Account**, and the pages then show that account. Each account takes the marks of a handbook once, so a mark you have removed does not come back from another device. **Do Not Ask Again** does not delete the earlier marks. Cooking collection marks and the cooking inventory are kept per account as well, in the cooking record (see [Cooking Recipe Workbench](recipes.md)). The current client or browser stores flower stock, the simulation slider limit and layout settings locally, and these do not sync between devices. Continuing with the same client profile or browser origin preserves access to the existing records. Clearing site data or changing profiles or devices may make them unavailable. Normal updates retain the existing keys and the legacy recipe and flower ID migrations.

| Local storage key | Contents |
| --- | --- |
| `maapetit-cuisine-owned-v1` | Cooking collection marks from earlier versions, read only to move them into the account record |
| `maapetit-cuisine-owned-migrated-v1` | The account that the marks on this device were moved into |
| `maapetit-creature-owned-v1`, `maapetit-crop-owned-v1`, `maapetit-flower-owned-v1`, `maapetit-furniture-owned-v1`, `maapetit-clothing-owned-v1`, `maapetit-neighbor-met-v1`, `maapetit-starsea-visited-v1`, `maapetit-starsea-chest-v1`, `maapetit-creature-from-bag-v1` | Marks from earlier versions, shared by all accounts. Once they were added to an account they are neither updated nor deleted |
| `maapetit-marks-for-accounts-v1` | Whether the marks from earlier versions on this device were added to an account, or you chose not to be asked again |
| `maapetit-flower-max-count-v1` | Layout plant-limit preference |
| `maapetit-flower-solver-seconds-v1` | Maximum solve time in seconds across flower families |
| `maapetit-flower-ledger-v1` | Parent reservations, planted counts and picking reminders |
| `maapetit-flower-journal-v1` | Optional observations and layouts |
| `maapetit-flower-inventory-v1` | Flower stock shared by the flower cards and the solver |
| `maapetit-flower-plan-v1` | Selected flower family, target colors, priorities and terrain |
| `maapetit-crop-meta-v1` | Planting level and Dream King pity counters |
| `maapetit-craft-queue-v1` | Furniture **Auto-Craft** queue, how much was ever taken off it, and how much of that for the latest run |
| `maapetit-craft-run-v1` | Which **Auto-Craft** run was started last, and how much was taken off the queue before it |

When a record that is kept for each account is still being read, cannot be read or could not be saved, a line under the page header says which one. As long as it is not known what is collected, the number is **?**, and the icons are pale and cannot be clicked.

If saving fails, the page says so. A mark that could not be saved is taken back. What is stored locally remains visible but may not survive closing or refreshing: check that local storage is allowed in the client or browser, and do not take what you still see for saved.

## Footprints

Open Footprints under Handbooks. Browse all entries and stage rewards before scanning. Hidden entries that have not appeared are collapsed by default. The game names in this catalog are in Simplified Chinese. Search by pinyin or pick a path. Toggle the hidden achievement filter after the divider to narrow the results. All paths only clears the path filter. Pick one status in the second row, such as Locked. Collapsed entries still count toward filter totals. Open more filters for groups. Switch between grid, list and group views. Cards and list rows show next-stage rewards for entries in progress and “No next stage” for stamped entries. Select In progress to filter by the next stage and select it again to clear the filter. Select the header progress to see the breakdown.

With the game set to Simplified Chinese, start in the world, phone or journal. Choose Scan footprints and start. Keep the window visible and do not touch the controls. The scanner opens the permanent tab, returns to the top and reads the list. It does not claim rewards or change pins. Wait for other tasks to finish first.

Use Ready to claim for pending rewards. Rank entries in progress by progress, amount left or Luca in the next stage. Gold stars indicate Footprints and blue bottles indicate Luca. Open a card to see each stage and the total rewards in the last row. Rescan after claiming. Records belong to each account and survive the daily reset. Removing furniture can lower the current counter without losing earlier stages.

Visible totals exclude unseen entries. A partial scan leaves earlier readings out of recommendations. Stopping discards this run. If the account cannot be verified, retry from the world.

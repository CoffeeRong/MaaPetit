from contextlib import nullcontext
import io
import os
from pathlib import Path
import sys

if isinstance(sys.stdout, io.TextIOWrapper):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if isinstance(sys.stderr, io.TextIOWrapper):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from maapetit.agent.run_plan import standalone_entry
from maapetit.agent.runtime_paths import data_directory
from maapetit.paths import app_root

project_dir = app_root()
data_dir = data_directory(project_dir)

if not os.environ.get("MAAFW_BINARY_PATH"):
    for maafw_dir in (project_dir / "maafw", Path.cwd() / "maafw"):
        if maafw_dir.is_dir():
            os.environ["MAAFW_BINARY_PATH"] = str(maafw_dir)
            break

from maapetit.agent.image_ocr import OCRWorker, ocr_worker


def _register_other_actions() -> None:
    import maapetit.agent.action.auto_recovery
    import maapetit.agent.action.bazaar_bridge_fishing
    import maapetit.agent.action.beachcombing
    import maapetit.agent.action.claim_tasks
    import maapetit.agent.action.close_game
    import maapetit.agent.action.coastal_fishing
    import maapetit.agent.action.coastal_route_test
    import maapetit.agent.action.custom_movement
    import maapetit.agent.action.daily_tasks
    import maapetit.agent.action.exploration
    import maapetit.agent.action.flower_placement
    import maapetit.agent.action.game_key
    import maapetit.agent.action.glenn_sell
    import maapetit.agent.action.inland_lake_fishing
    import maapetit.agent.action.pond_route
    import maapetit.agent.action.island_map
    import maapetit.agent.action.map_player_locate
    import maapetit.agent.action.minimap_goto
    import maapetit.agent.action.motion_calibrate_action
    import maapetit.agent.action.music_play
    import maapetit.agent.action.npc_chat
    import maapetit.agent.action.npc_visit
    import maapetit.agent.action.open_meteors
    import maapetit.agent.action.recipe_explore
    import maapetit.agent.action.recipe_hint
    import maapetit.agent.action.shop_bulk_buy
    import maapetit.agent.action.shop_item_scan
    import maapetit.agent.action.star_visit
    import maapetit.agent.action.start_game
    import maapetit.agent.action.tree_chopping
    import maapetit.agent.action.tree_chopping_pickup
    import maapetit.agent.album.wiring.album_scan  # refactored edition (maapetit.agent.layers)
    import maapetit.agent.backpack.wiring.backpack_scan  # refactored edition (maapetit.agent.layers)
    import maapetit.agent.footprints.wiring.footprint_scan
    import maapetit.agent.neighbors.wiring.neighbor_scan  # refactored edition (maapetit.agent.layers)
    import maapetit.agent.cooking.wiring.inventory_scan  # refactored edition (maapetit.agent.layers)
    import maapetit.agent.cooking.wiring.recipe_scan  # refactored edition (maapetit.agent.layers)
    import maapetit.agent.cooking.wiring.auto_cook  # refactored edition (maapetit.agent.layers)
    import maapetit.agent.cooking.wiring.value_cook  # refactored edition (maapetit.agent.layers)
    import maapetit.agent.crafting.wiring.craft_queue  # refactored edition (maapetit.agent.layers)
    import maapetit.agent.recognition.ui_template


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit("Usage: python -m maapetit.agent <socket_id>")

    # Only a single-entry workbench owns its agent for exactly one task.
    # Start its isolated recognizer before importing Maa and the action graph.
    shop = standalone_entry() == "MaaPetit_GlennFood"
    with ocr_worker(project_dir / "resource") if shop else nullcontext() as prepared:
        _serve(sys.argv[-1], prepared)


def register_actions(prepared: OCRWorker | None) -> None:
    import maapetit.agent.action.daily_config
    from maapetit.agent.action.glenn_food import register

    register(prepared)
    if prepared is None:
        _register_other_actions()


def _serve(socket_id: str, prepared: OCRWorker | None) -> None:
    from maa.agent.agent_server import AgentServer
    from maa.tasker import Tasker
    from maapetit.agent.log_rotation import configure_agent_log_rotation

    register_actions(prepared)
    agent_log_dir = data_dir / "debug" / "agent"
    agent_log_dir.mkdir(parents=True, exist_ok=True)
    Tasker.set_log_dir(str(agent_log_dir))
    configure_agent_log_rotation(agent_log_dir, Tasker.set_log_dir)
    if not AgentServer.start_up(socket_id):
        raise RuntimeError("AgentServer failed to start")
    if os.environ.get("MAAPETIT_NOTIFY_READY") == "1":
        print("MAAPETIT_AGENT_READY", flush=True)
    AgentServer.join()
    AgentServer.shut_down()


if __name__ == "__main__":
    main()

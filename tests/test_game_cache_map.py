import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
for _p in (str(ROOT), str(ROOT / "agent")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from maapetit.agent.navigation.flat_map import ChunkGrid, FlatMapBundle
from maapetit.agent.navigation.game_cache import (
    BtidLayerMask, NavGrid, WorldGrid,
)
from maapetit.agent.navigation.game_cache_map import (
    AmbiguousGameCacheAccountError, account_cache_tag, attach_game_cache,
    build_cache_bundle, compute_btid_inland_water_mask, flat_cell_to_world,
    make_cache_island_id, resolve_active_cache_uid, select_cache_set, world_grid_meta,
)


def _bundle() -> FlatMapBundle:
    # 13x9 个 chunk，正好对应 208x144 WorldGrid / 16；cell=1px 便于断言。
    xs = tuple(float(i * 16) for i in range(14))
    ys = tuple(float(i * 16) for i in range(10))
    grid = ChunkGrid(xs, ys, 16.0, 16.0, 16)
    return FlatMapBundle(np.zeros((144, 208, 3), np.uint8), grid, cell_meters=0.6)


class TestGameCacheMap(unittest.TestCase):
    def test_world_grid_meta_matches_208x144(self):
        meta = world_grid_meta(WorldGrid())
        self.assertEqual(meta["width"], 208)
        self.assertEqual(meta["height"], 144)
        self.assertEqual(meta["chunks_x"], 13)
        self.assertEqual(meta["chunks_y"], 9)
        self.assertEqual(meta["meters_per_cell"], 0.6)

    def test_flat_cell_to_world_uses_y_flip(self):
        grid = WorldGrid()
        x0, z0 = flat_cell_to_world(0, 0, grid)
        x1, z1 = flat_cell_to_world(207, 143, grid)
        self.assertAlmostEqual(x0, (320 - 416) * 0.6)
        self.assertAlmostEqual(z0, (128 + 144 - 1 - 208) * 0.6)
        self.assertAlmostEqual(x1, (320 + 207 - 416) * 0.6)
        self.assertAlmostEqual(z1, (128 + 144 - 1 - 143 - 208) * 0.6)

    def test_attach_rejects_chunk_count_mismatch(self):
        bundle = _bundle()
        fake_set = SimpleNamespace(
            root=Path("."), uid="1", scene=2, map_id=10000040, prefix="2_10000040",
            to_world_grid=lambda **_: SimpleNamespace(
                grid=WorldGrid(width=192, height=144), layers={}, polygon_count=0, nav_coverage=0.0,
            ),
        )
        with patch("maapetit.agent.navigation.game_cache_map.select_cache_set", return_value=fake_set):
            with self.assertRaises(ValueError):
                attach_game_cache(bundle, "unused")

    def test_attach_writes_world_meta_and_mpp(self):
        bundle = _bundle()
        world = SimpleNamespace(
            grid=WorldGrid(), layers={"OpenArea": object()}, polygon_count=12, nav_coverage=0.5,
        )
        fake_set = SimpleNamespace(
            root=Path("C:/cache"), uid="1", scene=2, map_id=10000040, prefix="2_10000040",
            to_world_grid=lambda **_: world,
        )
        with patch("maapetit.agent.navigation.game_cache_map.select_cache_set", return_value=fake_set):
            out, got_world, chosen = attach_game_cache(bundle, "unused")
        self.assertIs(out, bundle)
        self.assertIs(got_world, world)
        self.assertEqual(chosen.prefix, "2_10000040")
        self.assertEqual(out.registration["world_grid"]["width"], 208)
        self.assertEqual(out.registration["game_cache"]["layers"], ["OpenArea"])
        self.assertAlmostEqual(out.meters_per_pixel, 0.6 / 1.0, places=6)


    def test_build_cache_bundle_renders_terrain_and_grid(self):
        mask = np.zeros((16, 32), dtype=np.bool_)
        mask[4:12, 6:20] = True
        nav = NavGrid(
            height=np.zeros((16, 32), dtype=np.float32),
            flags=np.zeros((16, 32), dtype=np.uint16),
            coverage=np.zeros((16, 32), dtype=np.float32),
        )
        world = SimpleNamespace(
            grid=WorldGrid(width=32, height=16),
            layers={"OpenArea": BtidLayerMask("OpenArea", (), mask)},
            nav=nav, polygon_count=3, nav_coverage=0.0,
        )
        fake_set = SimpleNamespace(
            root=Path("C:/cache"), uid="1", scene=2, map_id=10000040, prefix="2_10000040",
            to_world_grid=lambda **_: world,
        )
        with patch("maapetit.agent.navigation.game_cache_map.select_cache_set", return_value=fake_set):
            bundle, got_world, chosen = build_cache_bundle("unused", cell_px=16)
        self.assertIs(got_world, world)
        self.assertEqual(chosen.prefix, "2_10000040")
        self.assertEqual(bundle.image.shape[:2], (256, 512))
        self.assertEqual((bundle.grid.chunks_x, bundle.grid.chunks_y), (2, 1))
        self.assertEqual(bundle.registration["map_source"], "game_cache")
        self.assertAlmostEqual(bundle.meters_per_pixel, 0.6 / 16.0, places=6)
        self.assertEqual(tuple(bundle.image[128, 200]), (86, 138, 86))

    def test_compute_btid_inland_water_mask_blocks_river_and_lip_but_preserves_dry_highland(self):
        gh, gw = 20, 20
        river_bank = np.zeros((gh, gw), dtype=np.bool_)
        open_area = np.zeros((gh, gw), dtype=np.bool_)
        fishing = np.zeros((gh, gw), dtype=np.bool_)

        # 构造由 RiverBank 四面围合的北河（行 4..6, 列 4..14）
        river_bank[3, 3:16] = True
        river_bank[7, 3:16] = True
        river_bank[3:8, 3] = True
        river_bank[3:8, 15] = True
        # 河内放置刷鱼点
        fishing[5, 8] = True
        # 河外南侧主岛：包含 OpenArea 平地（行 10..13）和非 OpenArea 的干地广场/高台（行 15..18）
        open_area[10:14, 4:15] = True

        # Unity NVDB 不抠空内陆河：河面依旧有有限高度和 coverage=1.0；
        # 同时在南河岸崖唇 (r=7, c=8) 放置低覆盖低高程过渡格（y=0.06, cov=0.56），
        # 在 (r=7, c=9) 放置高台南岸台唇（y=0.62, cov=0.61）。
        heights = np.full((gh, gw), 0.60, dtype=np.float32)
        coverage = np.ones((gh, gw), dtype=np.float32)
        heights[4:7, 4:15] = 0.02
        heights[7, 8] = 0.06
        coverage[7, 8] = 0.56
        heights[7, 9] = 0.62
        coverage[7, 9] = 0.61
        # 紧邻河道的瀑布跌水潭（NVDB y=-0.45）
        heights[8, 6] = -0.45

        masks = compute_btid_inland_water_mask(
            {
                "RiverBank": BtidLayerMask("RiverBank", (), river_bank),
                "OpenArea": BtidLayerMask("OpenArea", (), open_area),
                "Fishing": BtidLayerMask("Fishing", (), fishing),
            },
            (gh, gw),
            heights=heights,
            coverage=coverage,
        )
        # 围合内陆河（含有限高度多边形区）与刷鱼点必须被标记为内陆水
        self.assertTrue(bool(masks.inland_water[5, 8]))
        self.assertTrue(bool(masks.inland_water[4, 5]))
        self.assertTrue(bool(masks.blocked[5, 8]))
        # 紧邻河道的低覆盖崖唇 (7, 8) 须被拦截，但高台南岸 (7, 9) 不得被误封
        self.assertTrue(bool(masks.riverbank_lip_blocked[7, 8]))
        self.assertTrue(bool(masks.blocked[7, 8]))
        self.assertFalse(bool(masks.riverbank_lip_blocked[7, 9]))
        self.assertFalse(bool(masks.blocked[7, 9]))
        # 河外非 OpenArea 的干地广场/二层高台（行 15..18）绝不能被误封
        self.assertFalse(bool(masks.inland_water[16, 10]))
        self.assertFalse(bool(masks.blocked[16, 10]))
        # 紧邻内陆水的跌水深潭被吸收进内陆水
        # (7, 6) 是 RiverBank 阻隔，若深潭在 (6, 6) 已在河内；再验证紧邻 Fishing 点的外部跌水潭
        fishing2 = np.zeros((gh, gw), dtype=np.bool_)
        fishing2[9, 6] = True
        masks2 = compute_btid_inland_water_mask(
            {"RiverBank": river_bank, "OpenArea": open_area, "Fishing": fishing2},
            (gh, gw),
            heights=heights,
            coverage=coverage,
        )
        self.assertTrue(bool(masks2.inland_water[8, 6]))

    def _build_two_account_fixture(self, root: Path):
        import os
        from maapetit.agent.navigation.game_cache import GameCacheSet

        uid_old = "101111111"
        uid_new = "102222222"
        # 账号 A（旧账号）：图层多（3 层）但 navmesh 更旧
        nav_old = root / "Navmesh" / f"Uid_{uid_old}" / "navmesh_2_10000031_1.nav"
        nav_old.parent.mkdir(parents=True, exist_ok=True)
        nav_old.write_bytes(b"NVDB")
        os.utime(nav_old, (1700000000, 1700000000))
        btid_old_dir = root / "BlockTerrainInfo" / f"Uid_{uid_old}"
        btid_old_dir.mkdir(parents=True, exist_ok=True)
        btids_old = {}
        for lname in ("OpenArea", "Beach", "Farmland"):
            p = btid_old_dir / f"2_10000031_{lname}.bin"
            p.write_bytes(b"BTID")
            btids_old[lname] = p

        # 账号 B（当前活跃账号）：图层少（2 层）但 navmesh 更新
        nav_new = root / "Navmesh" / f"Uid_{uid_new}" / "navmesh_2_10000031_2.nav"
        nav_new.parent.mkdir(parents=True, exist_ok=True)
        nav_new.write_bytes(b"NVDB")
        os.utime(nav_new, (1800000000, 1800000000))
        btid_new_dir = root / "BlockTerrainInfo" / f"Uid_{uid_new}"
        btid_new_dir.mkdir(parents=True, exist_ok=True)
        btids_new = {}
        for lname in ("OpenArea", "Beach"):
            p = btid_new_dir / f"2_10000031_{lname}.bin"
            p.write_bytes(b"BTID")
            btids_new[lname] = p

        cs_old = GameCacheSet(root=root, uid=uid_old, scene=2, map_id=10000031, nav_path=nav_old, btid_paths=btids_old)
        cs_new = GameCacheSet(root=root, uid=uid_new, scene=2, map_id=10000031, nav_path=nav_new, btid_paths=btids_new)
        cid_old = make_cache_island_id("2_10000031", uid_old)
        cid_new = make_cache_island_id("2_10000031", uid_new)
        return uid_old, uid_new, cs_old, cs_new, cid_old, cid_new

    def test_multi_account_cache_selection_and_uid_hiding(self):
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            uid_old, uid_new, cs_old, cs_new, cid_old, cid_new = self._build_two_account_fixture(root)

            with patch("maapetit.agent.navigation.game_cache_map.discover_game_cache", return_value=[cs_old, cs_new]):
                # 1. 绑定当前账号 UID 时严格命中账号 B，绝不跨账号回退
                picked_new = select_cache_set(root, uid=f"CN:{uid_new}", strict_multi_account=True)
                self.assertIsNotNone(picked_new)
                assert picked_new is not None
                self.assertEqual(picked_new.uid, uid_new)
                self.assertIsNone(select_cache_set(root, uid="109999999", strict_multi_account=True))

                # 2. 严格多账号模式下未解析出 UID 时直接拒绝猜测，且异常消息不含原始 UID
                with self.assertRaises(AmbiguousGameCacheAccountError) as ctx:
                    select_cache_set(root, uid="", strict_multi_account=True)
                self.assertNotIn(uid_old, str(ctx.exception))
                self.assertNotIn(uid_new, str(ctx.exception))

                # 3. 非严格模式下优先最新 navmesh 修改时间而非旧账号图层数
                picked_latest = select_cache_set(root, uid="", strict_multi_account=False)
                self.assertIsNotNone(picked_latest)
                assert picked_latest is not None
                self.assertEqual(picked_latest.uid, uid_new)

                # 4. strict_multi_account 默认收紧为 True
                with self.assertRaises(AmbiguousGameCacheAccountError):
                    select_cache_set(root)
                with self.assertRaises(AmbiguousGameCacheAccountError):
                    build_cache_bundle(root)
                with self.assertRaises(AmbiguousGameCacheAccountError):
                    attach_game_cache(_bundle(), root)

            # 5. 合成缓存岛屿 ID 含账号隔离哈希，且不含原始 UID 明文
            self.assertNotEqual(cid_old, cid_new)
            self.assertEqual(len(account_cache_tag(uid_new)), 8)
            self.assertNotIn(uid_old, cid_old)
            self.assertNotIn(uid_new, cid_new)

            # 6. account_state.json 解析活跃账号 UID 与默认 Pipeline 开关
            cfg_dir = root / "config"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            (cfg_dir / "account_state.json").write_text(
                json.dumps({"current_uid": f"CN:{uid_new}", "accounts": {}}),
                encoding="utf-8",
            )
            self.assertEqual(resolve_active_cache_uid(root=root), uid_new)
            pipeline = json.loads((ROOT / "resource" / "pipeline" / "common.json").read_text(encoding="utf-8"))
            self.assertEqual(pipeline["MaaPetit_MinimapGoto"]["custom_action_param"].get("use_game_cache"), "inherit")

    def test_multi_account_minimap_goto_and_coastal_isolation(self):
        import tempfile
        from maapetit.agent.action.coastal_route_test import run_coastal_route_test
        from maapetit.agent.action.minimap_goto import run_minimap_goto
        from maapetit.agent.navigation.island_cache import IslandCacheStore
        from maapetit.agent.navigation.terrain_cost import TERRAIN_FLAT
        from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            uid_old, uid_new, cs_old, cs_new, cid_old, cid_new = self._build_two_account_fixture(root)
            logs: list[str] = []
            opt_in_ctx = SimpleNamespace(
                get_node_data=lambda name: (
                    {"action": "Custom", "custom_action_param": {"enabled": True}}
                    if name == "MaaPetit_GameCacheRead"
                    else {}
                )
            )
            fake_rt = SimpleNamespace(
                stopped=False,
                context=opt_in_ctx,
                log=lambda m, **_: logs.append(str(m)),
                sleep=lambda _s: None,
            )

            with patch("maapetit.agent.action.minimap_goto.resolve_active_cache_uid", return_value=""), patch(
                "maapetit.agent.navigation.game_cache_map.discover_game_cache", return_value=[cs_old, cs_new]
            ):
                res_amb = run_minimap_goto(
                    fake_rt,
                    target_cell=(8.0, 8.0),
                    cache_root=root / "islands",
                    game_cache_root=root,
                    use_game_cache=True,
                )
            self.assertFalse(res_amb.succeeded)
            self.assertEqual(res_amb.reason, "ambiguous_account_cache")
            self.assertTrue(all(uid_old not in m and uid_new not in m for m in logs))

            fake_grid = SimpleNamespace(
                shape=(16, 16), resolution_px=32, terrain=None, terrain_code=np.zeros((16, 16), dtype=np.uint8)
            )
            fake_built = (
                np.zeros((512, 512, 3), dtype=np.uint8),
                fake_grid,
                {"island_id": cid_new, "world_grid": {"width": 16, "height": 16, "meters_per_cell": 0.6}},
                None,
            )
            logs.clear()
            with patch("maapetit.agent.action.minimap_goto._build_grid_from_game_cache", return_value=fake_built):
                res_mis = run_minimap_goto(
                    fake_rt,
                    island_id=cid_old,
                    target_x=256.0,
                    target_y=256.0,
                    account_uid=uid_new,
                    cache_root=root / "islands",
                    use_game_cache=True,
                )
            self.assertFalse(res_mis.succeeded)
            self.assertEqual(res_mis.reason, "account_cache_mismatch")
            self.assertEqual(res_mis.island_id, cid_new)
            self.assertTrue(all(uid_old not in m and uid_new not in m for m in logs))

            store = IslandCacheStore(root / "islands")
            old_store_id = "home_old_account"
            gh, gw, res_px = 16, 16, 32
            wgrid = WeightedTraversableGrid(
                cost=np.ones((gh, gw), dtype=np.float32),
                jump_mask=np.zeros((gh, gw), dtype=np.uint8),
                terrain_code=np.full((gh, gw), TERRAIN_FLAT, dtype=np.uint8),
                resolution_px=res_px,
                pano_w=gw * res_px,
                pano_h=gh * res_px,
            )
            store.save_pano(old_store_id, np.zeros((gh * res_px, gw * res_px, 3), dtype=np.uint8))
            store.save_grid(old_store_id, wgrid)
            store.save_meta(
                old_store_id,
                {
                    "island_id": old_store_id,
                    "planet_name": "旧账号星球",
                    "world_grid": {"width": gw, "height": gh, "meters_per_cell": 0.6},
                    "game_cache": {"root": str(root), "uid": uid_old, "scene": 2, "map_id": 10000031},
                },
            )

            for iid_arg, use_gc in ((old_store_id, True), ("", False)):
                logs.clear()
                res_s = run_minimap_goto(
                    fake_rt,
                    island_id=iid_arg,
                    target_x=256.0,
                    target_y=256.0,
                    account_uid=uid_new,
                    cache_root=root / "islands",
                    game_cache_root=root,
                    use_game_cache=use_gc,
                )
                self.assertFalse(res_s.succeeded)
                self.assertEqual(res_s.reason, "account_cache_mismatch")
                self.assertTrue(all(uid_old not in m and uid_new not in m for m in logs))

            logs.clear()
            with patch("maapetit.agent.action.minimap_goto.resolve_active_cache_uid", return_value=""), patch(
                "maapetit.agent.navigation.game_cache_map.discover_game_cache", return_value=[cs_old, cs_new]
            ):
                res_store_amb = run_minimap_goto(
                    fake_rt,
                    island_id=old_store_id,
                    target_x=256.0,
                    target_y=256.0,
                    cache_root=root / "islands",
                    game_cache_root=root,
                    use_game_cache=None,
                )
                coast_amb = run_coastal_route_test(
                    fake_rt,
                    export_only=True,
                    cache_root=root / "islands",
                    game_cache_root=root,
                    use_game_cache=True,
                )
            self.assertFalse(res_store_amb.succeeded)
            self.assertEqual(res_store_amb.reason, "ambiguous_account_cache")
            self.assertFalse(coast_amb.succeeded)
            self.assertEqual(coast_amb.reason, "ambiguous_account_cache")
            self.assertTrue(all(uid_old not in m and uid_new not in m for m in logs))

            logs.clear()
            coast_mis = run_coastal_route_test(
                fake_rt,
                island_id=old_store_id,
                export_only=True,
                cache_root=root / "islands",
                game_cache_root=root,
                account_uid=uid_new,
                use_game_cache=False,
            )
            self.assertFalse(coast_mis.succeeded)
            self.assertEqual(coast_mis.reason, "account_cache_mismatch")
            self.assertTrue(all(uid_old not in m and uid_new not in m for m in logs))

    def test_multi_account_flat_import_persistence_and_reload_isolation(self):
        from dataclasses import dataclass
        import tempfile
        from maapetit.agent.action._island_flat import run_flat_map_import, try_flat_map_source
        from maapetit.agent.navigation.island_cache import IslandCacheStore

        @dataclass(frozen=True)
        class _FlatRes:
            succeeded: bool
            reason: str = ""

        @dataclass(frozen=True)
        class _ImpRes:
            succeeded: bool
            island_id: str = ""
            planet_name: str = ""
            trees: int = 0
            fruit: int = 0
            plain: int = 0
            buildings: int = 0
            updated: bool = False
            diag: str = ""
            reason: str = ""

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            uid_old, uid_new, cs_old, cs_new, cid_old, cid_new = self._build_two_account_fixture(root)
            logs: list[str] = []
            opt_in_ctx = SimpleNamespace(
                get_node_data=lambda name: (
                    {"action": "Custom", "custom_action_param": {"enabled": True}}
                    if name == "MaaPetit_GameCacheRead"
                    else {}
                )
            )
            fake_rt = SimpleNamespace(
                stopped=False,
                context=opt_in_ctx,
                log=lambda m, **_: logs.append(str(m)),
                sleep=lambda _s: None,
            )
            store = IslandCacheStore(root / "islands")

            with patch("maapetit.agent.navigation.game_cache_map.resolve_active_cache_uid", return_value=""), patch(
                "maapetit.agent.navigation.game_cache_map.discover_game_cache", return_value=[cs_old, cs_new]
            ):
                flat_amb = try_flat_map_source(
                    fake_rt,
                    store=store,
                    detector=SimpleNamespace(),
                    map_source="game_cache",
                    flat_map_dir=None,
                    resolution_px=16,
                    export_diagnostic=False,
                    refresh_approach=lambda *_a, **_kw: None,
                    save_artifacts=lambda *_a, **_kw: "",
                    result_cls=_FlatRes,
                    game_cache_root=root,
                    allow_game_cache=True,
                )
            self.assertIsNotNone(flat_amb)
            assert flat_amb is not None
            self.assertFalse(flat_amb.succeeded)
            self.assertEqual(flat_amb.reason, "ambiguous_account_cache")
            self.assertTrue(all(uid_old not in m and uid_new not in m for m in logs))

            seen_build_uids: list[str] = []

            def _fake_build_for_flat(root_arg=None, *, uid: str = "", strict_multi_account: bool = True, **_kw):
                seen_build_uids.append(uid)
                self.assertTrue(strict_multi_account)
                return _bundle(), SimpleNamespace(layers={"OpenArea": None}, polygon_count=1), cs_new

            with patch("maapetit.agent.navigation.game_cache_map.resolve_active_cache_uid", return_value=uid_new), patch(
                "maapetit.agent.navigation.game_cache_map.build_cache_bundle", side_effect=_fake_build_for_flat
            ), patch(
                "maapetit.agent.action._island_flat.run_flat_map_import",
                return_value=_FlatRes(True, "flat_map_imported"),
            ):
                flat_ok = try_flat_map_source(
                    fake_rt,
                    store=store,
                    detector=SimpleNamespace(),
                    map_source="game_cache",
                    flat_map_dir=None,
                    resolution_px=16,
                    export_diagnostic=False,
                    refresh_approach=lambda *_a, **_kw: None,
                    save_artifacts=lambda *_a, **_kw: "",
                    result_cls=_FlatRes,
                    game_cache_root=root,
                    allow_game_cache=True,
                )
            self.assertIsNotNone(flat_ok)
            assert flat_ok is not None
            self.assertTrue(flat_ok.succeeded)
            self.assertEqual(seen_build_uids, [uid_new])

            iso_store = IslandCacheStore(root / "isolated_islands")
            identical_img = np.full((144, 208, 3), (95, 145, 95), dtype=np.uint8)
            identical_img[20:120, 30:170] = (140, 175, 120)

            def _make_acct_bundle(uid_val: str) -> FlatMapBundle:
                tag = account_cache_tag(uid_val)
                cid_val = make_cache_island_id("2_10000031", uid_val)
                b = _bundle()
                b.image[:] = identical_img
                b.registration.update(
                    {
                        "map_source": "game_cache",
                        "island_id": cid_val,
                        "account_tag": tag,
                        "world_grid": {"width": 208, "height": 144, "meters_per_cell": 0.6, "uid": uid_val, "account_tag": tag},
                        "game_cache": {"root": str(root), "uid": uid_val, "account_tag": tag, "scene": 2, "map_id": 10000031},
                    }
                )
                return b

            def _save_to_store(st_obj, iid, clean_pano, center_rect, meta_d, grid_o, obj_res, ovs, *, calibration=None, export_diagnostic=False):
                st_obj.save_pano(iid, clean_pano)
                st_obj.save_center_thumb(iid, center_rect)
                st_obj.save_meta(iid, meta_d)
                st_obj.save_grid(iid, grid_o)
                st_obj.save_objects(iid, obj_res)
                st_obj.save_overrides(iid, ovs)
                if calibration is not None:
                    st_obj.save_calibration(iid, calibration)
                return ""

            imp_a = run_flat_map_import(
                fake_rt, store=iso_store, detector=SimpleNamespace(), bundle=_make_acct_bundle(uid_old),
                planet_name="home", resolution_px=16, export_diagnostic=False,
                refresh_approach=lambda o, _g: o, save_artifacts=_save_to_store, result_cls=_ImpRes, detect_objects=False,
            )
            imp_b = run_flat_map_import(
                fake_rt, store=iso_store, detector=SimpleNamespace(), bundle=_make_acct_bundle(uid_new),
                planet_name="home", resolution_px=16, export_diagnostic=False,
                refresh_approach=lambda o, _g: o, save_artifacts=_save_to_store, result_cls=_ImpRes, detect_objects=False,
            )
            self.assertTrue(imp_a.succeeded and imp_b.succeeded)
            self.assertEqual(imp_a.island_id, cid_old)
            self.assertEqual(imp_b.island_id, cid_new)
            self.assertNotEqual(imp_a.island_id, imp_b.island_id)

            cal_a = iso_store.load_calibration(cid_old)
            cal_a["v_walk_px_s"] = 123.45
            iso_store.save_calibration(cid_old, cal_a)
            ov_a = iso_store.load_overrides(cid_old)
            ov_a["excluded_ids"] = ["tree_only_in_a"]
            iso_store.save_overrides(cid_old, ov_a)

            imp_b_reload = run_flat_map_import(
                fake_rt, store=iso_store, detector=SimpleNamespace(), bundle=_make_acct_bundle(uid_new),
                planet_name="home", resolution_px=16, export_diagnostic=False,
                refresh_approach=lambda o, _g: o, save_artifacts=_save_to_store, result_cls=_ImpRes, detect_objects=False,
            )
            self.assertEqual(imp_b_reload.island_id, cid_new)
            self.assertNotEqual(iso_store.load_calibration(cid_new).get("v_walk_px_s"), 123.45)
            self.assertEqual(iso_store.load_overrides(cid_new).get("excluded_ids"), [])

            imp_a_reload = run_flat_map_import(
                fake_rt, store=iso_store, detector=SimpleNamespace(), bundle=_make_acct_bundle(uid_old),
                planet_name="home", resolution_px=16, export_diagnostic=False,
                refresh_approach=lambda o, _g: o, save_artifacts=_save_to_store, result_cls=_ImpRes, detect_objects=False,
            )
            self.assertEqual(imp_a_reload.island_id, cid_old)
            self.assertEqual(iso_store.load_calibration(cid_old).get("v_walk_px_s"), 123.45)
            self.assertEqual(iso_store.load_overrides(cid_old).get("excluded_ids"), ["tree_only_in_a"])

    def test_task_stopped_propagation_and_path_redaction_in_cache_flow(self):
        from dataclasses import dataclass
        import tempfile
        from maapetit.agent.action._island_flat import try_flat_map_source
        from maapetit.agent.navigation.game_cache_map import (
            check_existing_cache_account,
            redact_sensitive_path_text,
        )
        from maapetit.agent.navigation.island_cache import IslandCacheStore
        from maapetit.agent.task_control import TaskStopped

        @dataclass(frozen=True)
        class _FlatRes:
            succeeded: bool
            reason: str = ""

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            uid_old = "101111111"
            store = IslandCacheStore(root / "islands")
            logs: list[str] = []
            fake_rt = SimpleNamespace(stopped=False, log=lambda m, **_: logs.append(str(m)), sleep=lambda _s: None)

            stop_rt = SimpleNamespace(
                stopped=False,
                ocr=lambda **_kw: [],
                capture=lambda: np.zeros((720, 1280, 3), dtype=np.uint8),
            )
            with patch("maapetit.agent.stats_accounts.detect_account_key", side_effect=TaskStopped("stopped")):
                with self.assertRaises(TaskStopped):
                    resolve_active_cache_uid(stop_rt)
            with patch("maapetit.agent.account_state.load_account_state", side_effect=TaskStopped("stopped")):
                with self.assertRaises(TaskStopped):
                    resolve_active_cache_uid(None)
            with patch("maapetit.agent.navigation.game_cache_map.discover_game_cache", side_effect=TaskStopped("stopped")):
                with self.assertRaises(TaskStopped):
                    check_existing_cache_account(
                        {"game_cache": {"root": str(root), "uid": uid_old}},
                        island_id="home_old_account",
                        active_uid="",
                        allow_disk_probe=True,
                    )

            leaked_err = (
                f"[Errno 2] No such file or directory: "
                f"'C:\\Users\\alice\\AppData\\LocalLow\\Studio\\Navmesh\\Uid_{uid_old}\\navmesh_2_10000031_1.nav'"
            )
            sanitized = redact_sensitive_path_text(leaked_err)
            self.assertNotIn(uid_old, sanitized)
            self.assertNotIn("alice", sanitized)
            self.assertIn("navmesh_2_10000031_1.nav", sanitized)

            logs.clear()
            with patch(
                "maapetit.agent.navigation.game_cache_map.build_cache_bundle",
                side_effect=OSError(leaked_err),
            ) as mock_build:
                flat_err = try_flat_map_source(
                    fake_rt,
                    store=store,
                    detector=SimpleNamespace(),
                    map_source="game_cache",
                    flat_map_dir=None,
                    resolution_px=16,
                    export_diagnostic=False,
                    refresh_approach=lambda *_a, **_kw: None,
                    save_artifacts=lambda *_a, **_kw: "",
                    result_cls=_FlatRes,
                    game_cache_root=f"C:\\Users\\alice\\LocalLow\\Uid_{uid_old}",
                    allow_game_cache=True,
                )
            self.assertTrue(mock_build.called)
            self.assertIsNotNone(flat_err)
            assert flat_err is not None
            self.assertFalse(flat_err.succeeded)
            self.assertEqual(flat_err.reason, "game_cache_read_failed")
            self.assertTrue(all(uid_old not in m and "alice" not in m for m in logs))



class _OptInFakeContext:
    """模拟 MaaFramework Context，仅暴露 AllowGameCacheRead 全局节点数据。"""

    def __init__(self, enabled: bool | str | None = None) -> None:
        self._enabled = enabled

    def get_node_data(self, name: str) -> dict | None:
        if name != "MaaPetit_GameCacheRead" or self._enabled is None:
            return None
        return {"action": {"param": {"custom_action_param": {"enabled": self._enabled}}}}


class _OptInFakeRuntime:
    """最小 Runtime 替身，记录日志并暴露 context。"""

    def __init__(self, enabled: bool | str | None = None) -> None:
        self.context = _OptInFakeContext(enabled)
        self.logs: list[str] = []
        self.stopped = False

    def log(self, msg: str, **_kw: object) -> None:
        self.logs.append(str(msg))


def test_resolve_game_cache_read_enabled_matrix(tmp_path: Path) -> None:
    """全局开关作为硬上限：默认关闭；全局关闭压倒任务开启；全局开启后任务级可继承或关闭。"""
    from maapetit.agent.navigation.game_cache_map import resolve_game_cache_read_enabled

    rt_default = _OptInFakeRuntime(None)
    assert resolve_game_cache_read_enabled(rt_default, root=tmp_path) is False
    assert resolve_game_cache_read_enabled(rt_default, explicit=True, root=tmp_path) is False
    assert resolve_game_cache_read_enabled(rt_default, explicit="on", root=tmp_path) is False

    rt_off = _OptInFakeRuntime(False)
    assert resolve_game_cache_read_enabled(rt_off, explicit=True, root=tmp_path) is False
    assert resolve_game_cache_read_enabled(rt_off, explicit="on", root=tmp_path) is False
    assert resolve_game_cache_read_enabled(rt_off, explicit="inherit", root=tmp_path) is False

    rt_on = _OptInFakeRuntime(True)
    assert resolve_game_cache_read_enabled(rt_on, explicit=None, root=tmp_path) is True
    assert resolve_game_cache_read_enabled(rt_on, explicit="", root=tmp_path) is True
    assert resolve_game_cache_read_enabled(rt_on, explicit="inherit", root=tmp_path) is True
    assert resolve_game_cache_read_enabled(rt_on, explicit=True, root=tmp_path) is True
    assert resolve_game_cache_read_enabled(rt_on, explicit="on", root=tmp_path) is True
    assert resolve_game_cache_read_enabled(rt_on, explicit=False, root=tmp_path) is False
    assert resolve_game_cache_read_enabled(rt_on, explicit="off", root=tmp_path) is False

    import json
    # 无上下文节点时可从 mxu-MaaPetit.json 读取全局开关
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "mxu-MaaPetit.json").write_text(
        json.dumps({"globalOptionValues": {"AllowGameCacheRead": {"type": "switch", "value": True}}}),
        encoding="utf-8",
    )
    assert resolve_game_cache_read_enabled(rt_default, root=tmp_path) is True
    assert resolve_game_cache_read_enabled(rt_default, explicit="off", root=tmp_path) is False

    # caseName 形式（"Yes" / "No"）与缺少 get_node_data 的 .context 对象不得抛 AttributeError
    (cfg_dir / "mxu-MaaPetit.json").write_text(
        json.dumps({"globalOptionValues": {"AllowGameCacheRead": {"caseName": "Yes"}}}),
        encoding="utf-8",
    )
    bad_rt = SimpleNamespace(context=object())
    assert resolve_game_cache_read_enabled(bad_rt, root=tmp_path) is True
    (cfg_dir / "mxu-MaaPetit.json").write_text(
        json.dumps({"globalOptionValues": {"AllowGameCacheRead": {"caseName": "No"}}}),
        encoding="utf-8",
    )
    assert resolve_game_cache_read_enabled(bad_rt, root=tmp_path) is False


def test_default_opt_in_blocks_all_locallow_readers(tmp_path: Path) -> None:
    """默认配置（未开启全局开关）下，所有入口对 LocalLow 缓存文件与目录扫描保持零访问。"""
    import cv2
    from maapetit.agent.action._island_flat import attach_terrain_from_meta, try_flat_map_source
    from maapetit.agent.action.coastal_route_test import run_coastal_route_test
    from maapetit.agent.action.minimap_goto import run_minimap_goto
    from maapetit.agent.navigation.coordinates import IslandCoordinateMapper
    from maapetit.agent.navigation.game_cache_map import account_cache_tag, check_existing_cache_account
    from maapetit.agent.navigation.island_cache import IslandCacheStore
    from maapetit.agent.navigation.terrain_cost import TERRAIN_FLAT
    from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid

    rt = _OptInFakeRuntime(False)
    store = IslandCacheStore(tmp_path / "islands")
    grid = WeightedTraversableGrid(
        cost=np.ones((8, 8), dtype=np.float32),
        jump_mask=np.zeros((8, 8), dtype=np.uint8),
        terrain_code=np.full((8, 8), TERRAIN_FLAT, dtype=np.uint8),
        resolution_px=16,
        pano_w=128,
        pano_h=128,
    )
    pano = np.full((128, 128, 3), 120, dtype=np.uint8)
    meta_with_gc = {
        "island_id": "home_visual_saved",
        "planet_name": "home",
        "game_cache": {"root": str(tmp_path / "locallow"), "uid": "100000001", "scene": 2, "map_id": 10000040},
        "world_grid": {"gx_min": 0, "gz_min": 0, "width": 8, "height": 8, "meters_per_cell": 0.6},
    }
    store.save_pano("home_visual_saved", pano)
    store.save_grid("home_visual_saved", grid)
    store.save_meta("home_visual_saved", meta_with_gc)

    flat_dir = tmp_path / "flat_a"
    flat_dir.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(flat_dir / "live_stitched_square.png"), pano)

    def _boom(*_a, **_kw):
        raise AssertionError("默认关闭时不得访问 LocalLow 游戏缓存")

    with (
        patch("maapetit.agent.navigation.game_cache.discover_game_cache", side_effect=_boom),
        patch("maapetit.agent.navigation.game_cache_map.discover_game_cache", side_effect=_boom),
        patch("maapetit.agent.navigation.game_cache_map.select_cache_set", side_effect=_boom),
        patch("maapetit.agent.navigation.game_cache_map.build_cache_bundle", side_effect=_boom),
        patch("maapetit.agent.navigation.game_cache_map.attach_game_cache", side_effect=_boom),
        patch("maapetit.agent.navigation.game_cache_map.default_game_cache_root", side_effect=_boom),
    ):
        # 1. attach_terrain_from_meta 拒绝访问 LocalLow
        assert attach_terrain_from_meta(rt, grid, meta_with_gc) is False

        # 2. try_flat_map_source 对 game_cache 与 flat_cache 均直接拒绝
        res_gc = try_flat_map_source(
            rt,
            store=store,
            detector=SimpleNamespace(),
            map_source="game_cache",
            flat_map_dir=None,
            resolution_px=16,
            export_diagnostic=False,
            refresh_approach=lambda obj, _g: obj,
            save_artifacts=lambda **_kw: "",
            result_cls=lambda succeeded=False, reason="": SimpleNamespace(succeeded=succeeded, reason=reason),
            game_cache_root=tmp_path / "locallow",
            allow_game_cache=False,
        )
        assert res_gc is not None and res_gc.succeeded is False and res_gc.reason == "game_cache_disabled"

        res_fc = try_flat_map_source(
            rt,
            store=store,
            detector=SimpleNamespace(),
            map_source="flat_cache",
            flat_map_dir=flat_dir,
            resolution_px=16,
            export_diagnostic=False,
            refresh_approach=lambda obj, _g: obj,
            save_artifacts=lambda **_kw: "",
            result_cls=lambda succeeded=False, reason="": SimpleNamespace(succeeded=succeeded, reason=reason),
            game_cache_root=tmp_path / "locallow",
            allow_game_cache=False,
        )
        assert res_fc is not None and res_fc.succeeded is False and res_fc.reason == "game_cache_disabled"

        # 3. run_minimap_goto 显式或隐式（含 cache_ 前缀 + inherit）走纯缓存时均拒绝访问 LocalLow
        goto_res = run_minimap_goto(
            rt,
            island_id="game_cache",
            target_cell=(4.0, 4.0),
            cache_root=tmp_path / "islands",
            game_cache_root=tmp_path / "locallow",
            use_game_cache=True,
        )
        assert goto_res.succeeded is False and goto_res.reason == "game_cache_disabled"
        goto_cache_prefix = run_minimap_goto(
            rt,
            island_id="cache_2_10000040",
            target_cell=(4.0, 4.0),
            cache_root=tmp_path / "islands",
            game_cache_root=tmp_path / "locallow",
            use_game_cache="inherit",
        )
        assert goto_cache_prefix.succeeded is False and goto_cache_prefix.reason == "game_cache_disabled"

        # 4. run_coastal_route_test 默认关闭时零触达 LocalLow
        coastal_res = run_coastal_route_test(
            rt,
            island_id="game_cache",
            export_only=True,
            cache_root=tmp_path / "islands",
            game_cache_root=tmp_path / "locallow",
        )
        assert coastal_res.succeeded is False and coastal_res.reason == "game_cache_disabled"

        # 5. IslandCoordinateMapper.from_island_cache 不触发 LocalLow 读取且正确解析 world_grid
        mapper = IslandCoordinateMapper.from_island_cache(store, "home_visual_saved", runtime=rt)
        assert mapper.world_grid.width == 8 and mapper.world_grid.height == 8

        # 6. check_existing_cache_account 默认 fail-closed（allow_disk_probe=False）零磁盘探测
        assert (
            check_existing_cache_account(
                meta_with_gc,
                island_id="home_visual_saved",
                active_uid="",
            )
            == "ambiguous_account_cache"
        )
        assert (
            check_existing_cache_account(
                {"account_tag": account_cache_tag("100000001")},
                island_id="home_visual_saved",
                active_uid="",
            )
            == "ambiguous_account_cache"
        )
        assert (
            check_existing_cache_account(
                {"account_tag": account_cache_tag("100000001")},
                island_id="home_visual_saved",
                active_uid="100000001",
            )
            == "ok"
        )
        assert (
            check_existing_cache_account(
                {"planet_name": "home"},
                island_id="home_pure_visual",
                active_uid="",
            )
            == "ok"
        )


def test_global_on_task_off_blocks_flat_and_deep_localization_probes(tmp_path: Path) -> None:
    """全局开启 + 任务级关闭（allow_game_cache=False）时，flat 导入与深层定位/映射路径均不得探测 LocalLow。"""
    import cv2
    import json
    from maapetit.agent.action._island_flat import try_flat_map_source
    from maapetit.agent.navigation.coordinates import IslandCoordinateMapper
    from maapetit.agent.navigation.grid_diff_localizer import GridDiffCalibrator
    from maapetit.agent.navigation.terrain_cost import TERRAIN_FLAT
    from maapetit.agent.navigation.island_cache import IslandCacheStore
    from maapetit.agent.navigation.positioning import ImageRecognitionCalibrator
    from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid

    rt_global_on = _OptInFakeRuntime(True)
    store = IslandCacheStore(tmp_path / "islands")
    pano = np.full((128, 128, 3), 120, dtype=np.uint8)
    grid = WeightedTraversableGrid(
        cost=np.ones((8, 8), dtype=np.float32),
        jump_mask=np.zeros((8, 8), dtype=np.uint8),
        terrain_code=np.full((8, 8), TERRAIN_FLAT, dtype=np.uint8),
        resolution_px=16,
        pano_w=128,
        pano_h=128,
    )
    meta_gc = {
        "island_id": "home_flat_saved",
        "planet_name": "home",
        "game_cache": {"root": str(tmp_path / "locallow"), "uid": "100000001", "scene": 2, "map_id": 10000040},
        "world_grid": {"gx_min": 0, "gz_min": 0, "width": 8, "height": 8, "meters_per_cell": 0.6},
    }
    store.save_pano("home_flat_saved", pano)
    store.save_grid("home_flat_saved", grid)
    store.save_meta("home_flat_saved", meta_gc)

    flat_dir = tmp_path / "flat_only"
    flat_dir.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(flat_dir / "live_stitched_square.png"), pano)
    (flat_dir / "live_registration.json").write_text(
        json.dumps({"island_id": "home_flat_saved", "planet_name": "home"}),
        encoding="utf-8",
    )
    from maapetit.agent.navigation.flat_map import FlatMapBundle

    assert FlatMapBundle.load(flat_dir).registration.get("island_id") == "home_flat_saved"

    class _NoopDetector:
        def detect(self, _img, meta=None):
            return SimpleNamespace(buildings=[], trees=[], meta=meta or {})

    with (
        patch("maapetit.agent.navigation.game_cache_map._discover_distinct_cache_uids") as mock_discover,
        patch("maapetit.agent.navigation.game_cache_map.select_cache_set") as mock_select,
        patch("maapetit.agent.navigation.game_cache_map.default_game_cache_root") as mock_default_root,
    ):
        # 1. map_source="flat" + allow_game_cache=False 不探测 LocalLow
        res = try_flat_map_source(
            rt_global_on,
            store=store,
            detector=_NoopDetector(),
            map_source="flat",
            flat_map_dir=flat_dir,
            resolution_px=16,
            export_diagnostic=False,
            refresh_approach=lambda obj, _g: obj,
            save_artifacts=lambda *_a, **_kw: "",
            result_cls=lambda *args, **kwargs: SimpleNamespace(
                succeeded=args[0] if args else kwargs.get("succeeded", False),
            ),
            allow_game_cache=False,
        )
        assert res is not None and res.succeeded is True

        # 2. IslandCoordinateMapper.from_island_cache(..., allow_game_cache=False) 不回挂 LocalLow 高程
        mapper = IslandCoordinateMapper.from_island_cache(
            store, "home_flat_saved", runtime=rt_global_on, allow_game_cache=False
        )
        assert mapper is not None

        # 3. GridDiffLocalizer.calibrate(..., allow_game_cache=False) 不探测 LocalLow
        localizer = GridDiffCalibrator()
        assert (
            localizer.calibrate(
                rt_global_on,
                cache_root=tmp_path / "islands",
                island_id="home_flat_saved",
                allow_game_cache=False,
            )
            is None
        )

        # 4. ImageRecognitionCalibrator.calibrate(..., allow_game_cache=False) 不探测 LocalLow
        fake_summary = SimpleNamespace(
            succeeded=True,
            final_state=SimpleNamespace(value="ok"),
            pan_steps=0,
            zoomed_to_max=True,
            reached_boundary=False,
            elapsed_seconds=0.1,
            message="ok",
            frame=np.zeros((720, 1280, 3), dtype=np.uint8),
            detection=None,
        )
        with patch(
            "maapetit.agent.navigation.positioning.locate_player_on_map_closed_loop",
            return_value=fake_summary,
        ):
            cal = ImageRecognitionCalibrator()
            assert (
                cal.calibrate(
                    rt_global_on,
                    cache_root=tmp_path / "islands",
                    island_id="home_flat_saved",
                    allow_game_cache=False,
                )
                is None
            )

        # 5. 经由真实入口 _locate_player_anchor -> reprobe_player_on_map -> AxisIntersectionCalibrator / GridDiffCalibrator
        from maapetit.agent.action.minimap_goto import MapViewSession, _locate_player_anchor
        from maapetit.agent.navigation.axis_intersection_calibrator import AxisIntersectionCalibrator

        rt_global_on.capture = lambda: np.zeros((720, 1280, 3), dtype=np.uint8)
        rt_global_on.sleep = lambda _s: None
        rt_global_on.click = lambda *_a, **_kw: None
        rt_global_on.swipe = lambda *_a, **_kw: None
        with patch.object(AxisIntersectionCalibrator, "calibrate", wraps=AxisIntersectionCalibrator().calibrate) as spy_axis:
            with patch("maapetit.agent.navigation.axis_intersection_calibrator.horizontal_scale_of", return_value=1.0):
                _locate_player_anchor(
                    rt_global_on,
                    None,
                    None,
                    session=MapViewSession(),
                    self_name="",
                    planet_name="home",
                    cache_root=tmp_path / "islands",
                    island_id="home_flat_saved",
                    calibration_mode="axis_intersection",
                    allow_game_cache=False,
                )
            assert spy_axis.called
            assert spy_axis.call_args.kwargs.get("allow_game_cache") is False

    mock_discover.assert_not_called()
    mock_select.assert_not_called()
    mock_default_root.assert_not_called()


def test_island_map_init_and_update_pano_zero_touch_and_preserves_game_cache_meta(tmp_path: Path) -> None:
    """默认 pano 建图与增量更新零触达 LocalLow，且关闭开关时增量更新保留既有 meta 中的 game_cache 字段。"""
    from maapetit.agent.action.island_map import run_island_map_init, run_island_map_update
    from maapetit.agent.navigation.island_cache import IslandCacheStore
    from maapetit.agent.navigation.map_rectify import build_island_id
    from maapetit.agent.navigation.terrain_cost import TERRAIN_FLAT
    from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid

    rt_off = _OptInFakeRuntime(False)
    store = IslandCacheStore(tmp_path / "islands")
    pano = np.full((128, 128, 3), 140, dtype=np.uint8)
    grid = WeightedTraversableGrid(
        cost=np.ones((8, 8), dtype=np.float32),
        jump_mask=np.zeros((8, 8), dtype=np.uint8),
        terrain_code=np.full((8, 8), TERRAIN_FLAT, dtype=np.uint8),
        resolution_px=16,
        pano_w=128,
        pano_h=128,
    )
    frame = np.full((720, 1280, 3), 140, dtype=np.uint8)
    strip = pano.copy()
    existing_id = build_island_id("home", strip)
    old_gc = {"root": str(tmp_path / "locallow"), "uid": "100000001", "scene": 2, "map_id": 10000040}
    store.save_pano(existing_id, pano)
    store.save_grid(existing_id, grid)
    store.save_meta(
        existing_id,
        {
            "island_id": existing_id,
            "planet_name": "home",
            "game_cache": old_gc,
            "world_grid": {"gx_min": 0, "gz_min": 0, "width": 8, "height": 8, "meters_per_cell": 0.6},
        },
    )

    class _FakeSession:
        def open(self, _rt):
            from contextlib import nullcontext
            return nullcontext(frame)

    from maapetit.agent.navigation.map_objects import MapObjectResult

    class _NoopDetector:
        def detect(self, _img, meta=None):
            return MapObjectResult(detector="noop", meta=meta or {})

    def _fake_sweep(pano_cache, *_a, **_kw):
        pano_cache.pano_bgr = pano.copy()
        pano_cache.meta = {"tile_count": 1, "raw_tile_count": 1}
        return True

    def _boom(*_a, **_kw):
        raise AssertionError("默认 pano 模式不得访问 LocalLow")

    with (
        patch("maapetit.agent.navigation.game_cache.discover_game_cache", side_effect=_boom),
        patch("maapetit.agent.navigation.game_cache_map.discover_game_cache", side_effect=_boom),
        patch("maapetit.agent.navigation.game_cache_map.select_cache_set", side_effect=_boom),
        patch("maapetit.agent.navigation.game_cache_map.default_game_cache_root", side_effect=_boom),
        patch("maapetit.agent.action.island_map.read_planet_name", return_value="home"),
        patch("maapetit.agent.action.island_map._zoom_out_to_min", return_value=frame),
        patch("maapetit.agent.action.island_map._sweep_2d_rectified", side_effect=_fake_sweep),
        patch("maapetit.agent.action.island_map._rectify_pano_by_chunk_grid", return_value=(pano.copy(), None, None)),
        patch("maapetit.agent.action.island_map.locate_player_on_pano_detailed", return_value=None),
        patch("maapetit.agent.action.island_map.detect_map_player_pose", return_value=None),
        patch("maapetit.agent.action.island_map._read_self_name", return_value=""),
        patch("maapetit.agent.action.island_map.match_existing_island_id", return_value=existing_id),
        patch("maapetit.agent.action.island_map.IslandPanoramaCache.crop_map_strip", return_value=strip),
    ):
        init_res = run_island_map_init(
            rt_off,
            cache_root=tmp_path / "islands_init",
            detector=_NoopDetector(),
            map_session=_FakeSession(),
            export_diagnostic=False,
        )
        assert init_res.succeeded is True

        # 给现有 meta 写入已匹配的 active_uid 以允许无磁盘探测通过校验，验证更新后保留 game_cache 元数据
        with patch("maapetit.agent.navigation.game_cache_map.resolve_active_cache_uid", return_value="100000001"):
            upd_res = run_island_map_update(
                rt_off,
                cache_root=tmp_path / "islands",
                detector=_NoopDetector(),
                map_session=_FakeSession(),
                export_diagnostic=False,
            )
        assert upd_res.succeeded is True
        saved_meta = store.load_meta(existing_id) or {}
        assert saved_meta.get("game_cache") == old_gc


def test_coastal_route_test_follows_global_switch_and_prefers_saved_visual_store(tmp_path: Path) -> None:
    """coastal_route_test 默认继承全局开关；全局开启且 island_id 为空时，优先复用已有视觉岛屿缓存而非绕过直启纯缓存。"""
    from maapetit.agent.action.coastal_route_test import run_coastal_route_test
    from maapetit.agent.navigation.island_cache import IslandCacheStore
    from maapetit.agent.navigation.terrain_cost import TERRAIN_FLAT
    from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid

    rt_on = _OptInFakeRuntime(True)
    with patch(
        "maapetit.agent.action.minimap_goto._build_grid_from_game_cache",
        return_value=None,
    ) as mock_build:
        res = run_coastal_route_test(
            rt_on,
            island_id="game_cache",
            export_only=True,
            cache_root=tmp_path / "islands_empty",
            game_cache_root=tmp_path / "locallow",
        )
    assert mock_build.called
    assert res.succeeded is False and res.reason == "no_game_cache"

    # store 中已有视觉岛屿缓存且 island_id=""：全局开启时优先加载既有缓存，不调用 _build_grid_from_game_cache
    store = IslandCacheStore(tmp_path / "islands_saved")
    pano = np.full((128, 128, 3), 120, dtype=np.uint8)
    grid = WeightedTraversableGrid(
        cost=np.ones((8, 8), dtype=np.float32),
        jump_mask=np.zeros((8, 8), dtype=np.uint8),
        terrain_code=np.full((8, 8), TERRAIN_FLAT, dtype=np.uint8),
        resolution_px=16,
        pano_w=128,
        pano_h=128,
    )
    store.save_pano("home_visual_only", pano)
    store.save_grid("home_visual_only", grid)
    store.save_meta("home_visual_only", {"island_id": "home_visual_only", "planet_name": "home"})
    with patch(
        "maapetit.agent.action.minimap_goto._build_grid_from_game_cache",
        side_effect=AssertionError("已有视觉岛屿缓存时不得绕过直启纯缓存"),
    ):
        res_saved = run_coastal_route_test(
            rt_on,
            island_id="",
            export_only=True,
            cache_root=tmp_path / "islands_saved",
            game_cache_root=tmp_path / "locallow",
        )
    assert res_saved.island_id == "home_visual_only"


def test_interface_options_and_tasks_schema_for_game_cache_opt_in() -> None:
    """校验全局开关与两个任务级三态选项的默认分支、caution 标记与任务挂接完整一致。"""
    import json
    runtime_doc = json.loads((ROOT / "options" / "Runtime.json").read_text(encoding="utf-8"))
    assert "AllowGameCacheRead" in runtime_doc["global_option"]
    engine_section = next(s for s in runtime_doc["setting"] if s["name"] == "game_engine")
    assert "AllowGameCacheRead" in engine_section["option"]
    runtime_opts = runtime_doc["option"]
    allow_opt = runtime_opts["AllowGameCacheRead"]
    assert allow_opt["type"] == "switch"
    assert allow_opt["default_case"] == "No"
    yes_case = next(c for c in allow_opt["cases"] if c["name"] == "Yes")
    assert yes_case.get("caution") is True
    assert yes_case.get("description")

    gathering_opts = json.loads((ROOT / "options" / "Gathering.json").read_text(encoding="utf-8"))["option"]
    nav_doc = json.loads((ROOT / "tasks" / "Navigation.json").read_text(encoding="utf-8"))
    all_task_opts = {**gathering_opts, **nav_doc.get("option", {})}
    for key in ("IslandMap_UseGameCache", "MinimapGoto_UseGameCache"):
        opt = all_task_opts[key]
        assert opt["type"] == "select"
        assert opt["default_case"] == "inherit"
        assert [c["name"] for c in opt["cases"]] == ["inherit", "off", "on"]

    gathering_tasks = json.loads((ROOT / "tasks" / "Gathering.json").read_text(encoding="utf-8"))["task"]
    update_task = next(t for t in gathering_tasks if t["name"] == "island_map_update")
    assert "IslandMap_UseGameCache" in update_task["option"]
    map_source = gathering_opts["MapSource"]
    for case in map_source["cases"]:
        if case["name"] in ("pano", "flat", "game_cache", "flat_cache"):
            assert "IslandMap_UseGameCache" in case.get("option", [])
        else:
            assert "IslandMap_UseGameCache" not in case.get("option", [])

    goto_task = next(t for t in nav_doc["task"] if t["name"] == "minimap_goto")
    assert "MinimapGoto_UseGameCache" in goto_task["option"]

    no_case = next(c for c in allow_opt["cases"] if c["name"] == "No")
    assert no_case["pipeline_override"]["MaaPetit_GameCacheRead"]["custom_action_param"]["enabled"] is False
    assert yes_case["pipeline_override"]["MaaPetit_GameCacheRead"]["custom_action_param"]["enabled"] is True

    rt_pipe = json.loads((ROOT / "resource" / "pipeline" / "runtime_options.json").read_text(encoding="utf-8"))
    assert rt_pipe["MaaPetit_GameCacheRead"]["custom_action_param"]["enabled"] is False
    gath_pipe = json.loads((ROOT / "resource" / "pipeline" / "gathering.json").read_text(encoding="utf-8"))
    assert gath_pipe["MaaPetit_IslandMapInit"]["custom_action_param"]["use_game_cache"] == "inherit"
    assert gath_pipe["MaaPetit_IslandMapUpdate"]["custom_action_param"]["use_game_cache"] == "inherit"


def test_parse_tri_bool_supports_int_zero_and_one() -> None:
    """旧式 pipeline 数值 0/1 仍应被 parse_tri_bool 正确识别，不退化为继承。"""
    from maapetit.agent.navigation.game_cache_map import parse_tri_bool

    assert parse_tri_bool(0) is False
    assert parse_tri_bool(1) is True
    assert parse_tri_bool(2) is None
    assert parse_tri_bool("off") is False
    assert parse_tri_bool("on") is True
    assert parse_tri_bool("inherit") is None


def test_real_entry_global_on_task_off_blocks_minimap_goto_navmesh_and_island_map_init(tmp_path: Path) -> None:
    """全局开启 + 任务级关闭时，真实 run_minimap_goto 与 run_island_map_init 均不得加载 NavMesh 或探测 LocalLow。"""
    from maapetit.agent.action.island_map import run_island_map_init
    from maapetit.agent.action.minimap_goto import run_minimap_goto
    from maapetit.agent.navigation.island_cache import IslandCacheStore
    from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid

    rt_global_on = _OptInFakeRuntime(enabled=True)
    rt_global_on.capture = lambda: np.zeros((720, 1280, 3), dtype=np.uint8)  # type: ignore[attr-defined]
    rt_global_on.sleep = lambda _s: None  # type: ignore[attr-defined]
    store = IslandCacheStore(tmp_path / "islands")
    pano = np.full((128, 128, 3), 100, dtype=np.uint8)
    grid = WeightedTraversableGrid(
        cost=np.ones((16, 16), dtype=np.float32),
        jump_mask=np.zeros((16, 16), dtype=np.uint8),
        terrain_code=np.zeros((16, 16), dtype=np.uint8),
        resolution_px=8,
    )
    meta = {
        "island_id": "home_visual_real",
        "planet_name": "home",
        "game_cache": {"root": str(tmp_path / "locallow"), "uid": "100000001", "scene": 2, "map_id": 10000040},
        "world_grid": {"gx_min": 0, "gz_min": 0, "width": 16, "height": 16, "meters_per_cell": 0.6},
    }
    store.save_pano("home_visual_real", pano)
    store.save_grid("home_visual_real", grid)
    store.save_meta("home_visual_real", meta)

    with (
        patch("maapetit.agent.navigation.game_cache_map._discover_distinct_cache_uids") as mock_discover,
        patch("maapetit.agent.action.minimap_goto._try_load_navmesh_graph") as mock_navmesh,
        patch("maapetit.agent.action.minimap_goto._locate_player_anchor", return_value=None) as mock_anchor,
        patch("maapetit.agent.action.minimap_goto.pitch_to_top_down"),
    ):
        # 1. run_minimap_goto(use_game_cache="off") 走真实入口：不得加载 NavMesh，且向 _locate_player_anchor 传 allow_game_cache=False
        res_visual = run_minimap_goto(
            rt_global_on,
            island_id="home_visual_real",
            target_x=64.0,
            target_y=64.0,
            cache_root=tmp_path / "islands",
            account_uid="100000001",
            use_game_cache="off",
            prefer_navmesh=True,
            motion_driver=SimpleNamespace(release_all=lambda: None, adapter=None, move=lambda *_a, **_kw: None, stop=lambda: None),
            map_session=SimpleNamespace(close=lambda *_a, **_kw: None, is_visible=lambda *_a, **_kw: False),
        )
        assert res_visual.succeeded is False
        mock_navmesh.assert_not_called()
        mock_discover.assert_not_called()
        assert mock_anchor.called
        assert mock_anchor.call_args.kwargs.get("allow_game_cache") is False

        # 2. run_minimap_goto(island_id="game_cache", use_game_cache="off") 必须打出“本任务已关闭”日志
        rt_global_on.logs.clear()
        res_gc = run_minimap_goto(
            rt_global_on,
            island_id="game_cache",
            target_x=64.0,
            target_y=64.0,
            cache_root=tmp_path / "islands",
            use_game_cache="off",
        )
        assert res_gc.succeeded is False
        assert res_gc.reason == "game_cache_disabled"
        assert any("本任务已关闭读取游戏本地缓存" in msg for msg in rt_global_on.logs)

        # 3. run_island_map_init(map_source="game_cache", use_game_cache="off") 真实入口拒绝读取 LocalLow
        res_init = run_island_map_init(
            rt_global_on,
            cache_root=tmp_path / "islands",
            map_source="game_cache",
            use_game_cache="off",
        )
        assert res_init.succeeded is False
        assert res_init.reason == "game_cache_disabled"
        mock_discover.assert_not_called()


def test_minimap_goto_inherit_keeps_cache_direct_when_store_has_visual_island(tmp_path: Path) -> None:
    """全局开启 + MinimapGoto_UseGameCache=inherit + island_id='' 时，定点寻路仍应直启纯缓存（不因 store 已有视觉岛而被阻断）。"""
    from maapetit.agent.action.minimap_goto import run_minimap_goto
    from maapetit.agent.navigation.island_cache import IslandCacheStore
    from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid

    rt_global_on = _OptInFakeRuntime(enabled=True)
    store = IslandCacheStore(tmp_path / "islands")
    pano = np.full((128, 128, 3), 100, dtype=np.uint8)
    grid = WeightedTraversableGrid(
        cost=np.ones((16, 16), dtype=np.float32),
        jump_mask=np.zeros((16, 16), dtype=np.uint8),
        terrain_code=np.zeros((16, 16), dtype=np.uint8),
        resolution_px=8,
    )
    store.save_pano("home_existing_a", pano)
    store.save_grid("home_existing_a", grid)
    store.save_meta("home_existing_a", {"island_id": "home_existing_a", "planet_name": "home"})

    with patch("maapetit.agent.action.minimap_goto._build_grid_from_game_cache", return_value=None) as mock_build:
        res = run_minimap_goto(
            rt_global_on,
            island_id="",
            target_x=64.0,
            target_y=64.0,
            cache_root=tmp_path / "islands",
            use_game_cache="inherit",
        )
    assert mock_build.called
    assert res.succeeded is False
    assert res.reason == "no_game_cache"


def test_motion_calibration_and_query_player_position_propagate_global_opt_in(tmp_path: Path) -> None:
    """CalibrateMotion 与 query_player_position 在全局开启时应把 allow_game_cache 透传给底层重定位/校准器。"""
    from maapetit.agent.navigation.motion_calibration import run_multi_speed_calibration
    from maapetit.agent.navigation.positioning import (
        PositionCalibrationMode,
        get_position_calibrator,
        query_player_position,
    )
    from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid

    rt_global_on = _OptInFakeRuntime(enabled=True)
    rt_global_on.swipe = lambda *_a, **_kw: None  # type: ignore[attr-defined]
    pano_cache = SimpleNamespace(meta={"grid_rows": 4, "grid_cols": 4})
    grid = WeightedTraversableGrid(
        cost=np.ones((16, 16), dtype=np.float32),
        jump_mask=np.zeros((16, 16), dtype=np.uint8),
        terrain_code=np.zeros((16, 16), dtype=np.uint8),
        resolution_px=8,
    )
    h_rect = np.zeros((720, 1280, 3), dtype=np.uint8)

    with patch("maapetit.agent.navigation.motion_calibration.reprobe_player_on_map", return_value=None) as mock_reprobe:
        run_multi_speed_calibration(
            rt_global_on,
            pano_cache,  # type: ignore[arg-type]
            grid,
            h_rect,
            map_session=SimpleNamespace(),  # type: ignore[arg-type]
            motion_driver=SimpleNamespace(release_all=lambda: None),
            allow_game_cache=True,
        )
    assert mock_reprobe.called
    assert mock_reprobe.call_args.kwargs.get("allow_game_cache") is True

    cal = get_position_calibrator(PositionCalibrationMode.IMAGE_RECOGNITION.value)
    assert cal is not None
    with patch.object(cal, "calibrate", return_value=None) as mock_cal:
        query_player_position(
            rt_global_on,
            context=rt_global_on.context,
            cache_root=tmp_path / "islands",
            mode=PositionCalibrationMode.IMAGE_RECOGNITION.value,
        )
        assert mock_cal.called
        assert mock_cal.call_args.kwargs.get("allow_game_cache") is True

        mock_cal.reset_mock()
        query_player_position(
            rt_global_on,
            context=rt_global_on.context,
            cache_root=tmp_path / "islands",
            mode=PositionCalibrationMode.IMAGE_RECOGNITION.value,
            allow_game_cache=False,
        )
        assert mock_cal.called
        assert mock_cal.call_args.kwargs.get("allow_game_cache") is False


def test_resolve_game_cache_read_policy_tri_state() -> None:
    """resolve_game_cache_read_policy 应一次性正确解析全局上限与三态显式标志。"""
    from maapetit.agent.navigation.game_cache_map import resolve_game_cache_read_policy

    rt_off = _OptInFakeRuntime(enabled=False)
    rt_on = _OptInFakeRuntime(enabled=True)

    p_off_on = resolve_game_cache_read_policy(rt_off, explicit="on")
    assert (p_off_on.allowed, p_off_on.explicit_on, p_off_on.explicit_off) == (False, True, False)

    p_on_inherit = resolve_game_cache_read_policy(rt_on, explicit="inherit")
    assert (p_on_inherit.allowed, p_on_inherit.explicit_on, p_on_inherit.explicit_off) == (True, False, False)

    p_on_off = resolve_game_cache_read_policy(rt_on, explicit=0)
    assert (p_on_off.allowed, p_on_off.explicit_on, p_on_off.explicit_off) == (False, False, True)

    p_on_on = resolve_game_cache_read_policy(rt_on, explicit=1)
    assert (p_on_on.allowed, p_on_on.explicit_on, p_on_on.explicit_off) == (True, True, False)


def test_query_player_position_caps_explicit_allow_game_cache_true_when_global_off(tmp_path: Path) -> None:
    """全局关闭时，即使调用方显式传 allow_game_cache=True，query_player_position 也必须受全局上限约束返回 False。"""
    from maapetit.agent.navigation.positioning import (
        PositionCalibrationMode,
        get_position_calibrator,
        query_player_position,
    )

    rt_global_off = _OptInFakeRuntime(enabled=False)
    cal = get_position_calibrator(PositionCalibrationMode.IMAGE_RECOGNITION.value)
    assert cal is not None
    with patch.object(cal, "calibrate", return_value=None) as mock_cal:
        query_player_position(
            rt_global_off,
            context=rt_global_off.context,
            cache_root=tmp_path / "islands",
            mode=PositionCalibrationMode.IMAGE_RECOGNITION.value,
            allow_game_cache=True,
        )
        assert mock_cal.called
        assert mock_cal.call_args.kwargs.get("allow_game_cache") is False


def test_island_map_update_preserves_existing_local_terrain_when_cache_disabled(tmp_path: Path) -> None:
    """关闭 LocalLow 读取执行增量更新时，应保留本地既有 grid.terrain 且不触碰 LocalLow。"""
    from contextlib import nullcontext
    from maapetit.agent.action.island_map import run_island_map_update
    from maapetit.agent.navigation.island_cache import IslandCacheStore
    from maapetit.agent.navigation.jump_edges import HeightTerrain
    from maapetit.agent.navigation.map_objects import MapObjectResult
    from maapetit.agent.navigation.terrain_cost import TERRAIN_FLAT
    from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid

    rt_global_off = _OptInFakeRuntime(enabled=False)
    rt_global_off.capture = lambda: np.zeros((720, 1280, 3), dtype=np.uint8)  # type: ignore[attr-defined]
    rt_global_off.sleep = lambda _s: None  # type: ignore[attr-defined]

    store = IslandCacheStore(tmp_path / "islands")
    island_id = "home_terrain_keep"
    pano = np.full((128, 128, 3), 140, dtype=np.uint8)
    frame = np.full((720, 1280, 3), 140, dtype=np.uint8)
    saved_height = np.full((8, 8), 1.2, dtype=np.float32)
    old_grid = WeightedTraversableGrid(
        cost=np.ones((8, 8), dtype=np.float32),
        jump_mask=np.zeros((8, 8), dtype=np.uint8),
        terrain_code=np.full((8, 8), TERRAIN_FLAT, dtype=np.uint8),
        resolution_px=16,
        pano_w=128,
        pano_h=128,
        terrain=HeightTerrain(height=saved_height, cell_meters=0.6, jumps=None),
    )
    store.save_pano(island_id, pano)
    store.save_grid(island_id, old_grid)
    store.save_objects(island_id, MapObjectResult(detector="noop"))
    store.save_meta(
        island_id,
        {
            "island_id": island_id,
            "planet_name": "home",
            "grid_resolution_px": 16,
            "game_cache": {"root": str(tmp_path / "locallow"), "uid": "100000001", "scene": 2, "map_id": 10000040},
        },
    )

    class _FakeSession:
        def open(self, _rt):
            return nullcontext(frame)

    class _NoopDetector:
        def detect(self, _img, meta=None):
            return MapObjectResult(detector="noop", meta=meta or {})

    def _fake_sweep(pano_cache, *_a, **_kw):
        pano_cache.pano_bgr = pano.copy()
        pano_cache.meta = {"tile_count": 1, "raw_tile_count": 1}
        return True

    with (
        patch("maapetit.agent.navigation.game_cache_map._discover_distinct_cache_uids") as mock_discover,
        patch("maapetit.agent.action.island_map.is_star_sea_island", return_value=False),
        patch("maapetit.agent.action.island_map.read_planet_name", return_value="home"),
        patch("maapetit.agent.action.island_map._zoom_out_to_min", return_value=frame),
        patch("maapetit.agent.action.island_map._sweep_2d_rectified", side_effect=_fake_sweep),
        patch("maapetit.agent.action.island_map._rectify_pano_by_chunk_grid", return_value=(pano.copy(), None, None)),
        patch("maapetit.agent.navigation.game_cache_map.resolve_active_cache_uid", return_value="100000001"),
        patch("maapetit.agent.action.island_map.match_existing_island_id", return_value=island_id),
        patch("maapetit.agent.action.island_map._align_panorama_shift", return_value=(True, 0.0, 0.0, 1.0)),
        patch(
            "maapetit.agent.action.island_map.build_weighted_grid_from_panorama",
            return_value=WeightedTraversableGrid(
                cost=np.ones((8, 8), dtype=np.float32),
                jump_mask=np.zeros((8, 8), dtype=np.uint8),
                terrain_code=np.full((8, 8), TERRAIN_FLAT, dtype=np.uint8),
                resolution_px=16,
                pano_w=128,
                pano_h=128,
                terrain=None,
            ),
        ),
    ):
        res = run_island_map_update(
            rt_global_off,
            cache_root=tmp_path / "islands",
            use_game_cache="off",
            resolution_px=16,
            detector=_NoopDetector(),  # type: ignore[arg-type]
            map_session=_FakeSession(),  # type: ignore[arg-type]
            export_diagnostic=False,
        )

    assert res.succeeded is True
    mock_discover.assert_not_called()
    reloaded = store.load_grid(island_id)
    assert reloaded is not None and reloaded.terrain is not None
    assert np.allclose(reloaded.terrain.height, saved_height)


def test_run_calibrate_motion_and_map_player_locate_action_propagate_opt_in(tmp_path: Path) -> None:
    """run_calibrate_motion 与 MapPlayerLocateAction.run 真实入口应按全局开关透传 allow_game_cache。"""
    from maapetit.agent.action.map_player_locate import MapPlayerLocateAction
    from maapetit.agent.action.motion_calibrate_action import run_calibrate_motion
    from maapetit.agent.navigation.island_cache import IslandCacheStore
    from maapetit.agent.navigation.map_objects import MapObjectResult
    from maapetit.agent.navigation.positioning import PositionCalibrationMode
    from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid

    store = IslandCacheStore(tmp_path / "cache" / "islands")
    island_id = "home_cal_entry"
    pano = np.full((64, 64, 3), 100, dtype=np.uint8)
    grid = WeightedTraversableGrid(
        cost=np.ones((8, 8), dtype=np.float32),
        jump_mask=np.zeros((8, 8), dtype=np.uint8),
        terrain_code=np.zeros((8, 8), dtype=np.uint8),
        resolution_px=8,
    )
    store.save_pano(island_id, pano)
    store.save_grid(island_id, grid)
    store.save_objects(island_id, MapObjectResult(detector="noop"))
    store.save_meta(island_id, {"island_id": island_id, "planet_name": "home", "grid_resolution_px": 8})

    for global_on in (False, True):
        rt = _OptInFakeRuntime(enabled=global_on)
        rt.capture = lambda: np.zeros((720, 1280, 3), dtype=np.uint8)  # type: ignore[attr-defined]
        rt.sleep = lambda _s: None  # type: ignore[attr-defined]
        fake_session = SimpleNamespace(open=lambda *_a, **_kw: True, close=lambda *_a, **_kw: None)
        fake_driver = SimpleNamespace(release_all=lambda: None)
        with (
            patch("maapetit.agent.action.motion_calibrate_action.is_star_sea_island", return_value=False),
            patch("maapetit.agent.action.motion_calibrate_action.read_planet_name", return_value="home"),
            patch("maapetit.agent.action.motion_calibrate_action.run_multi_speed_calibration", return_value={"calibrated": False, "v_walk_px_s": 0.0, "v_sprint_px_s": 0.0, "v_slow_walk_px_s": 0.0, "deg_per_mouse_px": 0.0}) as mock_multi,
        ):
            run_calibrate_motion(
                rt,
                cache_root=tmp_path / "cache" / "islands",
                island_id=island_id,
                dry_run=True,
                motion_driver=fake_driver,
                map_session=fake_session,  # type: ignore[arg-type]
            )
            assert mock_multi.called
            assert mock_multi.call_args.kwargs.get("allow_game_cache") is global_on

        fake_argv = SimpleNamespace(custom_action_param='{"mode": "image_recognition", "island_id": "home_cal_entry"}', node_name="MaaPetit_MapPlayerLocate", task_detail=SimpleNamespace(task_id=1))
        with (
            patch("maapetit.agent.action.map_player_locate.Runtime", return_value=rt),
            patch("maapetit.agent.runtime_paths.data_directory", return_value=tmp_path),
            patch(
                "maapetit.agent.action.map_player_locate.resolve_position_calibration_mode",
                return_value=PositionCalibrationMode.IMAGE_RECOGNITION.value,
            ),
            patch("maapetit.agent.action.map_player_locate.query_player_position", return_value=None) as mock_qpp,
        ):
            MapPlayerLocateAction().run(rt.context, fake_argv)
            assert mock_qpp.called
            assert mock_qpp.call_args.kwargs.get("allow_game_cache") is global_on



def test_preserve_local_terrain_rejects_unaligned_or_mismatched_scale() -> None:
    """_preserve_existing_local_terrain 必须校验配准成功、分辨率/全景尺寸及平移上限，并在合法复用时保留 coastal_dock_runs。"""
    from maapetit.agent.action.island_map import _preserve_existing_local_terrain
    from maapetit.agent.navigation.jump_edges import HeightTerrain
    from maapetit.agent.navigation.terrain_cost import TERRAIN_FLAT
    from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid

    rt = _OptInFakeRuntime(enabled=False)
    saved_h = np.full((8, 8), 1.2, dtype=np.float32)

    def _make_grid(*, res: int = 16, pano_w: int = 128, pano_h: int = 128, with_terrain: bool = False) -> WeightedTraversableGrid:
        return WeightedTraversableGrid(
            cost=np.ones((8, 8), dtype=np.float32),
            jump_mask=np.zeros((8, 8), dtype=np.uint8),
            terrain_code=np.full((8, 8), TERRAIN_FLAT, dtype=np.uint8),
            resolution_px=res,
            pano_w=pano_w,
            pano_h=pano_h,
            meta={"coastal_dock_runs": [[1, 2]]} if with_terrain else {},
            terrain=HeightTerrain(height=saved_h, cell_meters=0.6, jumps=None) if with_terrain else None,
        )

    old_grid = _make_grid(with_terrain=True)

    # 配准未成功：拒绝复用
    g_unaligned = _make_grid()
    assert _preserve_existing_local_terrain(rt, g_unaligned, old_grid, alignment_ok=False, shift_xy=(0.0, 0.0)) is False
    assert g_unaligned.terrain is None

    # 分辨率不同：拒绝复用
    g_diff_res = _make_grid(res=8, pano_w=64, pano_h=64)
    assert _preserve_existing_local_terrain(rt, g_diff_res, old_grid, alignment_ok=True, shift_xy=(0.0, 0.0)) is False
    assert g_diff_res.terrain is None

    # 平移超单格：拒绝复用
    g_shifted = _make_grid()
    assert _preserve_existing_local_terrain(rt, g_shifted, old_grid, alignment_ok=True, shift_xy=(16.0, 0.0)) is False
    assert g_shifted.terrain is None

    # 配准成功 + 同尺度 + 小偏移：复用并保留 coastal_dock_runs
    g_ok = _make_grid()
    assert _preserve_existing_local_terrain(rt, g_ok, old_grid, alignment_ok=True, shift_xy=(2.0, -1.0)) is True
    assert g_ok.terrain is not None
    assert np.allclose(g_ok.terrain.height, saved_h)
    assert g_ok.meta.get("coastal_dock_runs") == [[1, 2]]


def test_island_map_init_reuse_preserves_local_terrain_and_world_grid_meta(tmp_path: Path) -> None:
    """run_island_map_init 在 allow_cache=False 复用旧岛并保留本地高程时，应同步保留 world_grid/game_cache 元数据与 coastal_dock_runs。"""
    from contextlib import nullcontext
    from maapetit.agent.action.island_map import run_island_map_init
    from maapetit.agent.navigation.island_cache import IslandCacheStore
    from maapetit.agent.navigation.jump_edges import HeightTerrain
    from maapetit.agent.navigation.map_objects import MapObjectResult
    from maapetit.agent.navigation.terrain_cost import TERRAIN_FLAT
    from maapetit.agent.navigation.weighted_grid import WeightedTraversableGrid

    rt_global_off = _OptInFakeRuntime(enabled=False)
    rt_global_off.capture = lambda: np.zeros((720, 1280, 3), dtype=np.uint8)  # type: ignore[attr-defined]
    rt_global_off.sleep = lambda _s: None  # type: ignore[attr-defined]

    store = IslandCacheStore(tmp_path / "islands")
    island_id = "home_init_reuse_keep"
    pano = np.full((128, 128, 3), 140, dtype=np.uint8)
    frame = np.full((720, 1280, 3), 140, dtype=np.uint8)
    saved_height = np.full((8, 8), 1.8, dtype=np.float32)
    saved_wg = {"gx_min": 0, "gz_min": 0, "width": 8, "height": 8, "meters_per_cell": 0.6}
    saved_gc = {"root": str(tmp_path / "locallow"), "uid": "100000001", "scene": 2, "map_id": 10000040}
    old_grid = WeightedTraversableGrid(
        cost=np.ones((8, 8), dtype=np.float32),
        jump_mask=np.zeros((8, 8), dtype=np.uint8),
        terrain_code=np.full((8, 8), TERRAIN_FLAT, dtype=np.uint8),
        resolution_px=16,
        pano_w=128,
        pano_h=128,
        meta={"coastal_dock_runs": [[3, 4]]},
        terrain=HeightTerrain(height=saved_height, cell_meters=0.6, jumps=None),
    )
    store.save_pano(island_id, pano)
    store.save_grid(island_id, old_grid)
    store.save_objects(island_id, MapObjectResult(detector="noop"))
    store.save_meta(
        island_id,
        {
            "island_id": island_id,
            "planet_name": "home",
            "grid_resolution_px": 16,
            "world_grid": saved_wg,
            "game_cache": saved_gc,
        },
    )

    class _FakeSession:
        def open(self, _rt):
            return nullcontext(frame)

    class _NoopDetector:
        def detect(self, _img, meta=None):
            return MapObjectResult(detector="noop", meta=meta or {})

    def _fake_sweep(pano_cache, *_a, **_kw):
        pano_cache.pano_bgr = pano.copy()
        pano_cache.meta = {"tile_count": 1, "raw_tile_count": 1}
        return True

    with (
        patch("maapetit.agent.navigation.game_cache_map._discover_distinct_cache_uids") as mock_discover,
        patch("maapetit.agent.action.island_map.is_star_sea_island", return_value=False),
        patch("maapetit.agent.action.island_map.read_planet_name", return_value="home"),
        patch("maapetit.agent.action.island_map._zoom_out_to_min", return_value=frame),
        patch("maapetit.agent.action.island_map._sweep_2d_rectified", side_effect=_fake_sweep),
        patch("maapetit.agent.action.island_map._rectify_pano_by_chunk_grid", return_value=(pano.copy(), None, None)),
        patch("maapetit.agent.navigation.game_cache_map.resolve_active_cache_uid", return_value="100000001"),
        patch("maapetit.agent.action.island_map.match_existing_island_id", return_value=island_id),
        patch("maapetit.agent.action.island_map._align_panorama_shift", return_value=(True, 0.0, 0.0, 1.0)),
        patch(
            "maapetit.agent.action.island_map.build_weighted_grid_from_panorama",
            return_value=WeightedTraversableGrid(
                cost=np.ones((8, 8), dtype=np.float32),
                jump_mask=np.zeros((8, 8), dtype=np.uint8),
                terrain_code=np.full((8, 8), TERRAIN_FLAT, dtype=np.uint8),
                resolution_px=16,
                pano_w=128,
                pano_h=128,
                terrain=None,
            ),
        ),
    ):
        res = run_island_map_init(
            rt_global_off,
            cache_root=tmp_path / "islands",
            use_game_cache="off",
            resolution_px=16,
            detector=_NoopDetector(),  # type: ignore[arg-type]
            map_session=_FakeSession(),  # type: ignore[arg-type]
            export_diagnostic=False,
        )

    assert res.succeeded is True
    assert res.island_id == island_id
    mock_discover.assert_not_called()
    reloaded_grid = store.load_grid(island_id)
    reloaded_meta = store.load_meta(island_id) or {}
    assert reloaded_grid is not None and reloaded_grid.terrain is not None
    assert np.allclose(reloaded_grid.terrain.height, saved_height)
    assert reloaded_grid.meta.get("coastal_dock_runs") == [[3, 4]]
    assert reloaded_meta.get("world_grid") == saved_wg
    assert reloaded_meta.get("game_cache") == saved_gc


if __name__ == "__main__":
    unittest.main()

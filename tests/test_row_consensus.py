"""Cross-row conflicts must be resolved by pixels, never by predicted displacements."""
import numpy as np
import pytest

from maapetit.agent.navigation import _panorama_planar as pano


@pytest.mark.parametrize("step", [1, 2, 3])
def test_feature_extraction_is_exact_on_views_and_preserves_immutable_pixels(step):
    import cv2

    image = np.random.default_rng(59).integers(0, 256, (196, 635, 3), np.uint8)
    image.flags.writeable = False
    view = image[:, ::step]
    f = view.astype(np.float32)
    signal = .60 * f[:, :, 1] + .60 * f[:, :, 2] - .20 * f[:, :, 0]
    assert np.array_equal(pano.extract_features(view), signal - cv2.GaussianBlur(signal, (0, 0), 11.))


def _turn(monkeypatch, *, columns, shift, reverse=False, fault=""):
    # Synthesize unrelated columns. The edge inputs model a wide search with
    # two bright, nearly featureless patches aliasing onto a shorter stride.
    rng = np.random.default_rng(columns * 11 + shift)
    h, w = 332, 528
    tiles = [rng.standard_normal((h + shift, w + 8), dtype=np.float32) * 16 for _ in range(columns)]
    order = list(range(columns))
    if reverse:
        order.reverse()
    previous = {i: tile[:h, :w] for i, tile in enumerate(tiles)}
    current = {columns+i: tiles[i][shift:, 3:3+w].copy() for i in reversed(range(columns))}
    cells = [(r, c) for r in range(2) for c in order]
    mask = np.full((h, w), 255, np.uint8)
    if fault == "hud":
        mask[:] = 0
    if fault in ("flat", "disjoint"):
        for i in range(1, columns - 1):
            current[i+columns][:] = 0 if fault == "flat" else rng.standard_normal((h, w)) * 16
    if fault == "periodic":
        for i in range(1, columns - 1):
            repeated = np.tile(tiles[i][:9, :w], (h // 9 + 1, 1))[:h]
            previous[i] = repeated
            current[i+columns] = np.roll(repeated, -(shift % 9), axis=0)
    index = {id(tile): i for i, tile in previous.items()}
    original = pano.match_overlap
    calls = []

    def observed(a, b, bounds, *args, **kw):
        if bounds[2] == 6 and bounds[0] == -round(.35 * 200):
            i = index[id(a)]
            if fault == "clean":
                return 3., shift, .95
            if i in ((0, 1) if fault == "one_side" else (0, columns-1)):
                dx = 57. if fault == "shear" and i == 0 else 3.
                return dx, shift + (-2 if i == 0 else 2), .95
            if i in ((2, 3) if fault == "one_side" else (1, 2)):
                return -9., shift * .61, .97 if fault == "tie" else .56
            return 0., 0., 0.
        calls.append(bounds)
        x, y, score = original(a, b, bounds, *args, **kw)
        if fault == "backwards" and bounds[3] < 0:
            return x+9, y, score
        return x, y, score

    monkeypatch.setattr(pano, "match_overlap", observed)
    edges = pano._cross_row(previous, current, cells, {}, mask, (200, shift))
    return edges, calls


@pytest.mark.parametrize("columns,shift", [(5, 103), (6, 146), (8, 178)])
@pytest.mark.parametrize("reverse", [False, True])
def test_disputed_turn_uses_independent_two_way_measurements(monkeypatch, columns, shift, reverse):
    edges, calls = _turn(monkeypatch, columns=columns, shift=shift, reverse=reverse)
    assert len({(i, j) for i, j, *_ in edges}) == len(edges) == columns
    assert all(abs(dy - shift) < 3 and abs(dx-3) < 1 for _, _, dx, dy, _ in edges)
    assert any(bounds[3] < 0 for bounds in calls)
    assert len(calls) <= 2 * columns


@pytest.mark.parametrize("fault", ["one_side", "shear", "tie", "flat", "periodic", "disjoint", "backwards", "hud", "clean"])
def test_no_repair_from_a_vote_alone_or_a_single_side(monkeypatch, fault):
    edges, calls = _turn(monkeypatch, columns=6, shift=151, fault=fault)
    if fault == "clean":
        assert len(edges) == 6 and not calls
        return
    if fault in ("one_side", "tie", "shear"):
        assert not calls
    assert len([dy for _, _, _, dy, _ in edges if abs(dy-151) < 12]) <= 2


@pytest.mark.parametrize("fault", ["flat", "periodic", "disjoint", "backwards", "hud"])
def test_anchors_cannot_win_by_silently_removing_unresolved_votes(monkeypatch, fault):
    edges, _ = _turn(monkeypatch, columns=4, shift=151, fault=fault)
    assert len(edges) == 4
    assert sum(dy < 120 for _, _, _, dy, _ in edges) == 2

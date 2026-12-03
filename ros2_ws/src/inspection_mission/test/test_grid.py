"""栅格与代价膨胀。"""

import pytest

from inspection_mission.grid import Grid

MAP = """
#######
#.....#
#.###.#
#..#..#
#######
"""


def test_from_ascii_shape():
    g = Grid.from_ascii(MAP)
    assert (g.width, g.height) == (7, 5)
    assert g.is_free((1, 1))
    assert not g.is_free((0, 0))
    assert not g.is_free((3, 2))


def test_ragged_ascii_is_padded():
    g = Grid.from_ascii("#.#\n#\n#.#")
    assert g.width == 3
    assert g.height == 3
    # 第二行补成 "###"
    assert not g.is_free((1, 1))
    assert g.is_free((1, 0))


def test_out_of_bounds_is_not_free():
    g = Grid.from_ascii(MAP)
    assert not g.is_free((-1, 1))
    assert not g.is_free((99, 1))


def test_fingerprint_is_stable_and_sensitive():
    a = Grid.from_ascii(MAP)
    b = Grid.from_ascii(MAP.replace("\n", "\r\n"))
    assert a.fingerprint() == b.fingerprint()
    assert a.fingerprint().startswith("sha256:")

    changed = Grid.from_ascii(MAP.replace("#..#..#", "#..#.##"))
    assert changed.fingerprint() != a.fingerprint()


def test_fingerprint_ignores_source_but_not_geometry():
    g1 = Grid.from_ascii("###\n#.#\n###")
    g2 = Grid.open_rect(3, 3)
    assert g1.fingerprint() == g2.fingerprint()


def test_inflate_grows_obstacles():
    g = Grid.open_rect(7, 7).inflate(1)
    assert not g.is_free((1, 1))       # 原本可通行的边界内一格被膨胀覆盖
    assert g.is_free((3, 3))


def test_inflate_zero_is_noop():
    g = Grid.from_ascii(MAP)
    assert g.inflate(0) is g


def test_neighbors_do_not_cut_corners():
    g = Grid.from_ascii(
        """
#####
#...#
#.#.#
#...#
#####
"""
    )
    # 从 (2,1) 斜向 (3,2) 会贴角穿过 (2,2) 的墙，必须被拒绝
    diag = dict(g.neighbors((2, 1), diagonal=True))
    assert (3, 2) not in diag
    orth = dict(g.neighbors((2, 1), diagonal=False))
    assert set(orth) == {(1, 1), (3, 1)}


def test_free_cells_matches_open_area():
    g = Grid.open_rect(4, 4)
    assert len(list(g.free_cells())) == 4


def test_render_marks():
    g = Grid.open_rect(3, 3)
    out = g.render({(1, 1): "A"})
    assert "A" in out
    assert out.splitlines()[1][1] == "A"


def test_invalid_rect():
    with pytest.raises(ValueError):
        Grid.open_rect(0, 3)

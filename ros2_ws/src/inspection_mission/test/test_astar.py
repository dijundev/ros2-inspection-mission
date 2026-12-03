"""A* 与路径后处理。"""

from inspection_mission.astar import astar, path_length, simplify
from inspection_mission.grid import Grid

WALL_MAP = """
#########
#.......#
#.#####.#
#.......#
#########
"""


def test_straight_line_path():
    g = Grid.open_rect(6, 4)
    path = astar(g, (1, 1), (4, 1))
    assert path is not None
    assert path[0] == (1, 1) and path[-1] == (4, 1)
    assert path_length(path) == 3.0


def test_path_detours_around_wall():
    g = Grid.from_ascii(WALL_MAP)
    path = astar(g, (1, 1), (7, 3))
    assert path is not None
    for cell in path:
        assert g.is_free(cell)
    # 必须绕到墙的另一端（y=3 或 y=1 的通道）
    assert any(c[1] == 3 for c in path)


def test_unreachable_returns_none():
    g = Grid.from_ascii(
        """
#####
#.#.#
#.#.#
#.#.#
#####
"""
    )
    assert astar(g, (1, 1), (3, 1)) is None


def test_start_equals_goal():
    g = Grid.open_rect(5, 5)
    assert astar(g, (2, 2), (2, 2)) == [(2, 2)]


def test_blocked_endpoints_return_none():
    g = Grid.open_rect(5, 5)
    assert astar(g, (0, 0), (2, 2)) is None
    assert astar(g, (2, 2), (4, 4)) is None
    assert astar(g, (-1, 0), (2, 2)) is None


def test_diagonal_is_not_longer():
    g = Grid.open_rect(9, 9)
    orth = astar(g, (1, 1), (7, 7), diagonal=False)
    diag = astar(g, (1, 1), (7, 7), diagonal=True)
    assert orth is not None and diag is not None
    assert len(diag) < len(orth)
    assert path_length(diag) < path_length(orth) + 1e-9


def test_cost_function_steers_away_from_expensive_cells():
    g = Grid.open_rect(7, 5)
    expensive = {(x, 2) for x in range(1, 6)}

    def cost(cell):
        return 8.0 if cell in expensive else 1.0

    cheap_path = astar(g, (1, 1), (5, 3))
    costly_path = astar(g, (1, 1), (5, 3), cost_fn=cost)
    assert cheap_path is not None and costly_path is not None
    # 有代价的情况下，进入高代价格的数量必须更少
    assert sum(1 for c in costly_path if c in expensive) <= sum(1 for c in cheap_path if c in expensive)


def test_expansion_limit_returns_none():
    g = Grid.open_rect(40, 40)
    assert astar(g, (1, 1), (38, 38), max_expansions=10) is None


def test_simplify_drops_collinear_points():
    path = [(0, 0), (1, 0), (2, 0), (3, 0), (3, 1)]
    assert simplify(path) == [(0, 0), (3, 0), (3, 1)]


def test_simplify_keeps_short_paths():
    assert simplify([(0, 0)]) == [(0, 0)]
    assert simplify([(0, 0), (1, 1)]) == [(0, 0), (1, 1)]

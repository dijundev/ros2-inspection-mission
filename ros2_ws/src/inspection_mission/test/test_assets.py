"""资产一致性测试：地图、点位表、示例计划三者不能各自漂移。

这类测试比单元测试更值得写——线上最典型的故障不是函数写错，而是"地图改了、
计划还是旧的"，然后车按旧地图撞墙。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from inspection_mission.astar import astar
from inspection_mission.grid import Grid
from inspection_mission.plan import PointsTable, validate

REPO = Path(__file__).resolve().parents[3]
BRINGUP = REPO / "src" / "inspection_bringup"
POINTS = Path(__file__).resolve().parents[1] / "config" / "points.json"
MAP = BRINGUP / "config" / "fake_map.txt"
DEMO_PLAN = BRINGUP / "missions" / "demo_plan.json"


@pytest.fixture(scope="module")
def grid() -> Grid:
    return Grid.from_ascii(MAP.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def table() -> PointsTable:
    return PointsTable.from_dict(json.loads(POINTS.read_text(encoding="utf-8")))


def test_map_rows_are_rectangular(grid: Grid) -> None:
    assert grid.width > 0 and grid.height > 0
    assert len(grid.blocked) == grid.height
    assert all(len(row) == grid.width for row in grid.blocked)


def test_fingerprint_is_stable(grid: Grid) -> None:
    # 地图内容一变就必须显式改这里，等于强迫作者确认"这一改要不要重跑计划生成"
    assert grid.fingerprint() == "sha256:9bfce495dff0f48a5d86f852b7def794"


def test_demo_plan_matches_map_and_points(grid: Grid, table: PointsTable) -> None:
    ok, errors, normalized = validate(
        DEMO_PLAN.read_text(encoding="utf-8"), table, grid.fingerprint()
    )
    assert ok, errors
    assert normalized


def test_every_point_is_free_and_reachable(grid: Grid, table: PointsTable) -> None:
    start = (1, 1)
    assert grid.is_free(start)
    for point_id in table.ids():
        p = table.get(point_id)
        cell = (int(round(p.x / 0.5)), int(round(p.y / 0.5)))
        assert grid.is_free(cell), f"{point_id} 落在障碍物上 {cell}"
        assert astar(grid, start, cell) is not None, f"{point_id} 从起点不可达"


def test_pgm_map_is_in_sync_with_ascii(grid: Grid) -> None:
    """mapping 产物（PGM）必须和 ASCII 事实源同尺寸，避免 map_server 加载出旧图。"""
    pgm = BRINGUP / "maps" / "demo_map.pgm"
    if not pgm.exists():
        pytest.skip("demo_map.pgm 未生成，先跑 tools/ascii_to_pgm.py")
    header = pgm.read_bytes().split(b"\n", 3)
    assert header[0] == b"P5"
    width, height = (int(x) for x in header[1].split())
    assert (width, height) == (grid.width, grid.height)

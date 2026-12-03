"""A* 全局规划。

只做栅格上的最短路，不碰控制器；代价函数可注入，方便把「靠近机柜减速」
之类的惩罚项塞进来（见 cost.py 的用法说明）。
"""

from __future__ import annotations

import heapq
from typing import Callable, Optional

from .grid import Cell, Grid

CostFn = Callable[[Cell], float]


def _manhattan(a: Cell, b: Cell) -> float:
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def _octile(a: Cell, b: Cell) -> float:
    dx = abs(a[0] - b[0])
    dy = abs(a[1] - b[1])
    return (dx + dy) + ((2 ** 0.5) - 2) * min(dx, dy)


def astar(
    grid: Grid,
    start: Cell,
    goal: Cell,
    *,
    diagonal: bool = False,
    cost_fn: Optional[CostFn] = None,
    max_expansions: int = 200_000,
) -> list[Cell] | None:
    """返回含起点与终点的路径；不可达返回 None。

    cost_fn(cell) 返回进入该格的额外代价倍数，默认 1.0。
    """
    if not grid.in_bounds(start) or not grid.in_bounds(goal):
        return None
    if not grid.is_free(start) or not grid.is_free(goal):
        return None
    if start == goal:
        return [start]

    heuristic = _octile if diagonal else _manhattan
    open_heap: list[tuple[float, int, Cell]] = []
    counter = 0
    heapq.heappush(open_heap, (heuristic(start, goal), counter, start))

    g_score: dict[Cell, float] = {start: 0.0}
    came_from: dict[Cell, Cell] = {}
    closed: set[Cell] = set()
    expansions = 0

    while open_heap:
        _, _, current = heapq.heappop(open_heap)
        if current in closed:
            continue
        if current == goal:
            path = [current]
            while path[-1] != start:
                path.append(came_from[path[-1]])
            path.reverse()
            return path

        closed.add(current)
        expansions += 1
        if expansions > max_expansions:
            return None

        base = g_score[current]
        for nxt, step_cost in grid.neighbors(current, diagonal=diagonal):
            if nxt in closed:
                continue
            mult = cost_fn(nxt) if cost_fn else 1.0
            tentative = base + step_cost * mult
            if tentative < g_score.get(nxt, float("inf")):
                g_score[nxt] = tentative
                came_from[nxt] = current
                counter += 1
                heapq.heappush(open_heap, (tentative + heuristic(nxt, goal), counter, nxt))
    return None


def path_length(path: list[Cell]) -> float:
    """路径长度，米；栅格分辨率按 1 米/格算，由调用方按比例缩放。"""
    total = 0.0
    for (x1, y1), (x2, y2) in zip(path, path[1:]):
        total += ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
    return total


def simplify(path: list[Cell]) -> list[Cell]:
    """去掉共线的中间点，减少 setpoint 数量。"""
    if len(path) < 3:
        return list(path)
    out = [path[0]]
    for prev, cur, nxt in zip(path, path[1:], path[2:]):
        dx1, dy1 = cur[0] - prev[0], cur[1] - prev[1]
        dx2, dy2 = nxt[0] - cur[0], nxt[1] - cur[1]
        if (dx1, dy1) != (dx2, dy2):
            out.append(cur)
    out.append(path[-1])
    return out

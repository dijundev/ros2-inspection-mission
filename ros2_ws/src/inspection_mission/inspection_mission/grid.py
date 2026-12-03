"""二维栅格地图。

纯 Python，不依赖 ROS，可在没有工作空间的机器上直接 pytest。
地图指纹（fingerprint）用于把「计划附着在哪张地图上」这件事固化下来：
地图一改，旧计划一律失效，避免按过期地图派发任务。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Iterator

Cell = tuple[int, int]

FREE_CHARS = frozenset(" .osSgGcC")  # 起点/点位标记按可通行处理


@dataclass(frozen=True)
class Grid:
    """不可变栅格。blocked[y][x] == True 表示该格被占据。"""

    width: int
    height: int
    blocked: tuple[tuple[bool, ...], ...]
    source: str = ""

    # ---------------- 构造 ----------------

    @classmethod
    def from_ascii(cls, text: str) -> "Grid":
        lines = [ln.rstrip() for ln in text.splitlines()]
        while lines and not lines[0]:
            lines.pop(0)
        while lines and not lines[-1]:
            lines.pop()
        if not lines:
            raise ValueError("empty map")
        width = max(len(ln) for ln in lines)
        rows: list[tuple[bool, ...]] = []
        for ln in lines:
            padded = ln.ljust(width, "#")
            rows.append(tuple(ch not in FREE_CHARS for ch in padded))
        return cls(width=width, height=len(rows), blocked=tuple(rows), source=text)

    @classmethod
    def open_rect(cls, width: int, height: int) -> "Grid":
        if width <= 0 or height <= 0:
            raise ValueError("width/height must be positive")
        inner: list[tuple[bool, ...]] = []
        for y in range(height):
            edge = y in (0, height - 1)
            row = []
            for x in range(width):
                row.append(edge or x in (0, width - 1))
            inner.append(tuple(row))
        return cls(width=width, height=height, blocked=tuple(inner))

    # ---------------- 查询 ----------------

    def in_bounds(self, cell: Cell) -> bool:
        x, y = cell
        return 0 <= x < self.width and 0 <= y < self.height

    def is_free(self, cell: Cell) -> bool:
        if not self.in_bounds(cell):
            return False
        x, y = cell
        return not self.blocked[y][x]

    def free_cells(self) -> Iterator[Cell]:
        for y in range(self.height):
            for x in range(self.width):
                if not self.blocked[y][x]:
                    yield (x, y)

    def neighbors(self, cell: Cell, diagonal: bool = False) -> Iterator[tuple[Cell, float]]:
        x, y = cell
        steps = [(1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0)]
        if diagonal:
            d = 2 ** 0.5
            steps += [(1, 1, d), (1, -1, d), (-1, 1, d), (-1, -1, d)]
        for dx, dy, cost in steps:
            nxt = (x + dx, y + dy)
            if self.is_free(nxt):
                if diagonal and dx and dy:
                    # 不允许贴角穿墙
                    if not (self.is_free((x + dx, y)) and self.is_free((x, y + dy))):
                        continue
                yield nxt, cost

    # ---------------- 代价膨胀 ----------------

    def inflate(self, radius: int) -> "Grid":
        """把障碍按切比雪夫半径膨胀，给机器人留出安全边距。"""
        if radius <= 0:
            return self
        rows: list[tuple[bool, ...]] = []
        for y in range(self.height):
            row = []
            for x in range(self.width):
                if self.blocked[y][x]:
                    row.append(True)
                    continue
                hit = False
                for dy in range(-radius, radius + 1):
                    ny = y + dy
                    if ny < 0 or ny >= self.height:
                        continue
                    for dx in range(-radius, radius + 1):
                        nx = x + dx
                        if nx < 0 or nx >= self.width:
                            continue
                        if self.blocked[ny][nx]:
                            hit = True
                            break
                    if hit:
                        break
                row.append(hit)
            rows.append(tuple(row))
        return Grid(width=self.width, height=self.height, blocked=tuple(rows), source=self.source)

    # ---------------- 指纹 ----------------

    def fingerprint(self) -> str:
        lines = []
        for y in range(self.height):
            lines.append("".join("#" if b else "." for b in self.blocked[y]))
        blob = "\n".join(lines).encode("utf-8")
        return "sha256:" + hashlib.sha256(blob).hexdigest()[:32]

    def render(self, marks: dict[Cell, str] | None = None) -> str:
        marks = marks or {}
        out = []
        for y in range(self.height):
            row = []
            for x in range(self.width):
                ch = "#" if self.blocked[y][x] else "."
                row.append(marks.get((x, y), ch))
            out.append("".join(row))
        return "\n".join(out)

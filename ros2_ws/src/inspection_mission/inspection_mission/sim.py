"""纯 Python 的假机器人，用来在 CI 上跑完整执行链路，不依赖 ROS / Gazebo。

它模拟的是**行为**，不是物理：按栅格走 A*、按米数累积虚拟时间、按注入的故障
返回失败。这样 30 个 pytest 用例可以覆盖「导航失败重试 / 动作失败跳过 / 电量
中断续航 / 取消 / 断点续跑」这些真机上很难复现的路径。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

from .astar import astar, path_length
from .grid import Cell, Grid
from .plan import Point, Step
from .runner import ActionResult, NavResult


@dataclass
class VirtualClock:
    t: float = 0.0
    tick: float = 1.0

    def __call__(self) -> float:
        self.t += self.tick
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += seconds
        return self.t


@dataclass
class SimNavigator:
    """按栅格走 A*，把路径长度换算成耗时。"""

    grid: Grid
    speed: float = 0.5                     # 米/秒，栅格按 1 米/格
    start: Cell = (1, 1)
    fail_points: set[str] = field(default_factory=set)
    fail_times: int = 1                    # 每个失败点前 N 次失败，用来测重试
    blocked_points: set[str] = field(default_factory=set)
    diagonal: bool = False
    resolution: float = 1.0                # 米/格：点位给的是米坐标时必须设成地图分辨率

    position: Cell = field(init=False)
    total_distance: float = field(default=0.0, init=False)
    trips: int = field(default=0, init=False)
    _fail_budget: dict[str, int] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        self.position = self.start
        for pid in self.fail_points:
            self._fail_budget[pid] = self.fail_times

    def _cell_of(self, p: Point) -> Cell:
        # 点位表里的坐标是 map 坐标系下的米；栅格索引是整数。分辨率不是 1 的时候
        # 直接 round(x) 会把 4.0m 当成第 4 格（实际是第 8 格），于是点位全落到墙里。
        r = self.resolution if self.resolution > 0 else 1.0
        return (int(round(p.x / r)), int(round(p.y / r)))

    def goto(self, target: Point, *, timeout: float, cancel: Callable[[], bool]) -> NavResult:
        pid = target.point_id
        if pid in self.blocked_points:
            return NavResult(ok=False, message=f"target {pid} is occupied", recovery_count=2)

        budget = self._fail_budget.get(pid, 0)
        if budget > 0:
            self._fail_budget[pid] = budget - 1
            return NavResult(ok=False, message=f"injected nav failure at {pid}", recovery_count=1)

        goal = self._cell_of(target)
        if not self.grid.is_free(goal):
            return NavResult(ok=False, message=f"goal {goal} not free", recovery_count=0)

        path = astar(self.grid, self.position, goal, diagonal=self.diagonal)
        if path is None:
            return NavResult(ok=False, message=f"no path from {self.position} to {goal}", recovery_count=3)

        # 路径长度按格数算，换算成米要乘分辨率；否则 0.5 米/格的图上里程会翻倍，
        # 电量掉得比真车快一倍，回充会被无缘无故触发。
        r = self.resolution if self.resolution > 0 else 1.0
        dist = path_length(path) * r
        elapsed = dist / max(self.speed, 1e-6)
        if elapsed > timeout:
            return NavResult(ok=False, message=f"timeout after {elapsed:.1f}s", elapsed=elapsed, distance=dist)

        if cancel():
            return NavResult(ok=False, message="canceled", elapsed=elapsed * 0.5, distance=dist * 0.5)

        self.position = goal
        self.total_distance += dist
        self.trips += 1
        return NavResult(ok=True, message="reached", elapsed=elapsed, distance=dist)


@dataclass
class SimActionExecutor:
    """按动作类型累计虚拟耗时；可注入「某点位某动作必失败」。"""

    fail_actions: set[str] = field(default_factory=set)
    fail_pairs: set[tuple[str, str]] = field(default_factory=set)
    cost_sec: dict[str, float] = field(default_factory=lambda: {"thermal_scan": 8.0, "gas_sample": 12.0})
    default_cost: float = 3.0
    executed: list[tuple[str, str]] = field(default_factory=list)
    elapsed_total: float = field(default=0.0, init=False)

    def execute(self, step: Step, *, cancel: Callable[[], bool]) -> ActionResult:
        if cancel():
            return ActionResult(ok=False, message="canceled before action")
        pair = (step.point_id, step.action)
        if pair in self.fail_pairs:
            return ActionResult(ok=False, message=f"injected action failure at {pair[0]}/{pair[1]}")
        if step.action in self.fail_actions:
            return ActionResult(ok=False, message=f"injected action failure: {step.action}")
        self.executed.append(pair)
        self.elapsed_total += self.cost_sec.get(step.action, self.default_cost)
        return ActionResult(ok=True, message="ok")


@dataclass
class SimBattery:
    """电量按「已走距离 + 已执行动作」线性下降，充电时按 rate 回升。"""

    percent: float = 100.0
    drain_per_meter: float = 0.35
    drain_per_action: float = 0.6
    recharge_per_poll: float = 6.0
    charging: bool = False

    def consume(self, *, meters: float = 0.0, actions: int = 0) -> float:
        self.percent -= meters * self.drain_per_meter + actions * self.drain_per_action
        self.percent = max(self.percent, 0.0)
        return self.percent

    def poll(self) -> float:
        if self.charging:
            self.percent = min(100.0, self.percent + self.recharge_per_poll)
        return self.percent

    def dock(self) -> bool:
        self.charging = True
        return True


def ascii_map_with_points(width: int = 9, height: int = 7) -> tuple[Grid, dict[str, Point]]:
    """构造一张带一道墙的地图，点位分布在墙两侧，测试里当固定夹具用。"""
    lines = []
    for y in range(height):
        row = []
        for x in range(width):
            if y in (0, height - 1) or x in (0, width - 1):
                row.append("#")
            elif x == 4 and y not in (3,):
                row.append("#")
            else:
                row.append(".")
        lines.append("".join(row))
    grid = Grid.from_ascii("\n".join(lines))
    points = {
        "P01": Point("P01", 1, 1, 0.0, "配电房入口"),
        "P02": Point("P02", 2, 5, 0.0, "机柜 A 排"),
        "P03": Point("P03", 6, 1, 0.0, "机柜 B 排"),
        "P04": Point("P04", 7, 5, 3.14, "仪表墙"),
        "P05": Point("P05", 3, 3, 1.57, "门口通道"),
    }
    return grid, points


def plan_json_for(points: dict[str, Point], fingerprint: str, mission_id: str = "M-TEST") -> str:
    import json

    return json.dumps(
        {
            "mission_id": mission_id,
            "map_fingerprint": fingerprint,
            "steps": [
                {"point_id": "P01", "action": "visual_check", "params": {}, "timeout_sec": 30},
                {"point_id": "P02", "action": "thermal_scan", "params": {"roi": "cabinet"}, "timeout_sec": 60},
                {"point_id": "P03", "action": "read_gauge", "params": {"gauge": "G1"}, "timeout_sec": 30},
                {"point_id": "P04", "action": "inspect_meter", "params": {}, "timeout_sec": 45},
            ],
        },
        ensure_ascii=False,
    )


def euclid(a: Cell, b: Cell) -> float:
    return math.dist(a, b)

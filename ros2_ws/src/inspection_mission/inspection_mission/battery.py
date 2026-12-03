"""低电量回充状态机。

真机上电量读取抖动很大：一次瞬时掉到 20% 就让机器人从场地中间往回跑，是最让人
恼火的行为。所以这里做了三件事：

1. **迟滞**：低于 low_percent 才触发，高于 resume_percent 才恢复，中间是死区；
2. **连续确认**：需要连续 N 次采样都低于阈值才动作，单次毛刺不触发；
3. **先停后动**：触发时先让上层把当前点位收尾（abort 当前 step），再走回充，
   而不是一边执行动作一边往充电桩开。

状态：NORMAL → LOW → DOCKING → CHARGING → READY → （恢复任务）NORMAL
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class ChargeState(Enum):
    NORMAL = "normal"
    LOW = "low"
    DOCKING = "docking"
    CHARGING = "charging"
    READY = "ready"


class Action(Enum):
    NONE = "none"
    STOP_AND_DOCK = "stop_and_dock"
    WAIT = "wait"
    RESUME = "resume"


@dataclass
class BatteryGuard:
    low_percent: float = 25.0
    resume_percent: float = 80.0
    require_consecutive: int = 2

    state: ChargeState = ChargeState.NORMAL
    last_percent: float = 100.0
    _low_hits: int = 0
    _high_hits: int = 0
    triggers: int = 0
    resumes: int = 0

    def __post_init__(self) -> None:
        if not 0 < self.low_percent < self.resume_percent <= 100:
            raise ValueError("require 0 < low_percent < resume_percent <= 100")
        if self.require_consecutive < 1:
            raise ValueError("require_consecutive must be >= 1")

    def update(self, percent: float, *, charging: bool = False, docked: bool = False) -> Action:
        """喂一次电量采样，返回上层应当执行的动作。"""
        if percent < 0 or percent > 100:
            raise ValueError(f"percent out of range: {percent}")
        self.last_percent = percent

        if self.state in (ChargeState.NORMAL, ChargeState.LOW):
            if percent < self.low_percent:
                self._low_hits += 1
                if self._low_hits >= self.require_consecutive:
                    self._low_hits = 0
                    self.state = ChargeState.LOW
                    self.triggers += 1
                    return Action.STOP_AND_DOCK
                self.state = ChargeState.LOW
                return Action.NONE
            self._low_hits = 0
            if self.state is ChargeState.LOW:
                # 电量自己回来了（比如刚换完电池），不必回充
                self.state = ChargeState.NORMAL
            return Action.NONE

        if self.state is ChargeState.DOCKING:
            if docked:
                self.state = ChargeState.CHARGING
                return Action.WAIT
            return Action.WAIT

        if self.state is ChargeState.CHARGING:
            if percent >= self.resume_percent and (charging or docked):
                self.state = ChargeState.READY
                self.resumes += 1
                return Action.RESUME
            return Action.WAIT

        if self.state is ChargeState.READY:
            # 只发一次 RESUME，之后回到 NORMAL，避免每轮采样都触发一次恢复
            self.state = ChargeState.NORMAL
            return Action.NONE

        return Action.NONE

    # 上层收到 GO_DOCK 之后回调这两个，把状态推进到 DOCKING / CHARGING
    def on_dock_started(self) -> None:
        if self.state is not ChargeState.LOW:
            raise RuntimeError(f"on_dock_started from {self.state.value}")
        self.state = ChargeState.DOCKING

    def on_dock_reached(self, *, docked: bool = True) -> None:
        if self.state is not ChargeState.DOCKING:
            raise RuntimeError(f"on_dock_reached from {self.state.value}")
        if docked:
            self.state = ChargeState.CHARGING

    def on_dock_failed(self, reason: str = "") -> None:
        """对接失败退回 LOW，等下一轮采样再试；不在这里重试到死。"""
        if self.state is ChargeState.DOCKING:
            self.state = ChargeState.LOW
            self._low_hits = 0

    def reset(self) -> None:
        self.state = ChargeState.NORMAL
        self._low_hits = 0
        self._high_hits = 0

    def needs_charge(self) -> bool:
        return self.state in (ChargeState.LOW, ChargeState.DOCKING, ChargeState.CHARGING)

    def describe(self) -> str:
        return (
            f"battery={self.last_percent:.1f}% state={self.state.value} "
            f"low<{self.low_percent}% resume>{self.resume_percent}% "
            f"triggers={self.triggers} resumes={self.resumes}"
        )

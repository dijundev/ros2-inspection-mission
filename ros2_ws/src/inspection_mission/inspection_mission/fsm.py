"""任务终态机（terminal-state machine）。

ROS 2 的 Action 有 goal / feedback / result / cancel 四个语义位，很容易写出
「取消之后又来了一个 feedback」「已经 abort 了还发 succeeded」这类问题。
这里把所有状态收进一张显式转移表：非法转移直接抛异常，而不是静默忽略——
静默忽略会在真机上表现成「动作做完了但上层以为还在跑」。

终态（SUCCEEDED / ABORTED / CANCELED / REJECTED）一旦进入，只能靠 reset() 回到 IDLE。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Iterator


class State(IntEnum):
    IDLE = 0
    RUNNING = 1
    SUCCEEDED = 2
    ABORTED = 3
    CANCELED = 4
    REJECTED = 5
    PAUSED_FOR_CHARGE = 6
    RESUMED = 7


TERMINAL: frozenset[State] = frozenset(
    {State.SUCCEEDED, State.ABORTED, State.CANCELED, State.REJECTED}
)

# 合法转移：from -> {to, ...}
TRANSITIONS: dict[State, frozenset[State]] = {
    State.IDLE: frozenset({State.RUNNING, State.REJECTED, State.CANCELED}),
    State.RUNNING: frozenset(
        {
            State.RUNNING,            # 自转移：下一步 / 继续执行
            State.SUCCEEDED,
            State.ABORTED,
            State.CANCELED,
            State.PAUSED_FOR_CHARGE,
        }
    ),
    State.PAUSED_FOR_CHARGE: frozenset(
        {
            State.PAUSED_FOR_CHARGE,  # 充电中反复上报电量
            State.RESUMED,
            State.CANCELED,
            State.ABORTED,
        }
    ),
    State.RESUMED: frozenset({State.RUNNING, State.SUCCEEDED, State.ABORTED, State.CANCELED}),
    # 终态没有出边
    State.SUCCEEDED: frozenset(),
    State.ABORTED: frozenset(),
    State.CANCELED: frozenset(),
    State.REJECTED: frozenset(),
}

REASON_REQUIRED_FROM = frozenset({State.ABORTED, State.CANCELED, State.REJECTED})


class IllegalTransition(RuntimeError):
    def __init__(self, src: State, dst: State, reason: str = ""):
        self.src = src
        self.dst = dst
        self.reason = reason
        detail = f"illegal transition {src.name} -> {dst.name}"
        if reason:
            detail += f" ({reason})"
        super().__init__(detail)


@dataclass
class Transition:
    src: State
    dst: State
    reason: str
    t: float


class MissionFSM:
    """单次任务的状态机。一个 mission 一个实例，不复用。"""

    def __init__(self, mission_id: str = "", *, clock=None):
        self.mission_id = mission_id
        self._state = State.IDLE
        self._reason = ""
        self._history: list[Transition] = []
        self._t = 0.0
        self._clock = clock
        self._cancel_requested = False

    # ---------------- 只读属性 ----------------

    @property
    def state(self) -> State:
        return self._state

    @property
    def reason(self) -> str:
        return self._reason

    @property
    def is_terminal(self) -> bool:
        return self._state in TERMINAL

    @property
    def cancel_requested(self) -> bool:
        return self._cancel_requested

    @property
    def history(self) -> tuple[Transition, ...]:
        return tuple(self._history)

    def can(self, dst: State) -> bool:
        return dst in TRANSITIONS[self._state]

    # ---------------- 转移 ----------------

    def _now(self) -> float:
        if self._clock is not None:
            return float(self._clock())
        self._t += 0.1
        return self._t

    def to(self, dst: State, reason: str = "") -> State:
        src = self._state
        if not self.can(dst):
            raise IllegalTransition(src, dst, reason or self._reason)
        if dst in REASON_REQUIRED_FROM and not reason:
            raise IllegalTransition(src, dst, "reason is mandatory when entering a failure terminal state")
        self._state = dst
        self._reason = reason
        self._history.append(Transition(src=src, dst=dst, reason=reason, t=self._now()))
        return dst

    # 语义化入口，节点与 runner 只用这些，不直接拼 State

    def start(self) -> State:
        return self.to(State.RUNNING, "mission started")

    def reject(self, reason: str) -> State:
        return self.to(State.REJECTED, reason)

    def step_done(self, note: str = "") -> State:
        return self.to(State.RUNNING, note or "step completed")

    def succeed(self, reason: str = "all steps completed") -> State:
        return self.to(State.SUCCEEDED, reason)

    def abort(self, reason: str) -> State:
        return self.to(State.ABORTED, reason)

    def request_cancel(self, reason: str = "cancel requested by client") -> State:
        """取消请求只做标记；真正落到 CANCELED 由当前步骤的 cancel 回调完成。

        这样避免「取消时机器人还在动」——必须在 setpoint 层面停稳再进终态。
        """
        self._cancel_requested = True
        if self._state is State.IDLE:
            return self.to(State.CANCELED, reason)
        if self._state in TERMINAL:
            return self._state
        self._reason = reason
        return self._state

    def cancel(self, reason: str = "canceled") -> State:
        return self.to(State.CANCELED, reason)

    def pause_for_charge(self, reason: str) -> State:
        return self.to(State.PAUSED_FOR_CHARGE, reason)

    def resume(self, reason: str = "charge finished") -> State:
        return self.to(State.RESUMED, reason)

    def reset(self) -> State:
        if not self.is_terminal and self._state is not State.IDLE:
            raise IllegalTransition(self._state, State.IDLE, "reset only allowed from IDLE or a terminal state")
        self._state = State.IDLE
        self._reason = ""
        self._cancel_requested = False
        self._history.clear()
        return self._state

    # ---------------- 调试 ----------------

    def trace(self) -> Iterator[str]:
        for tr in self._history:
            yield f"{tr.src.name} -> {tr.dst.name}  [{tr.reason}]"

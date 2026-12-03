"""任务执行器：把计划、状态机、串行队列、电量、日志串成一条能被测试的流程。

分层意图：
- ``MissionRunner`` 只认 ``Navigator`` / ``ActionExecutor`` 两个 Protocol，
  不知道底下是 Nav2、Gazebo 还是一个纯 Python 的假机器人；
- 真实节点（mission_manager.py）负责把 Action 回调接到这两个 Protocol 上；
- 测试里给一个 ``SimNavigator``，整条链路就能在 CI 上跑。

每步固定顺序：查取消 → 查电量 → 导航 → 执行动作 → 落盘。
任何一步失败都不会「部分成功」，要么重试，要么按配置跳过。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Protocol

from .battery import Action as ChargeAction
from .battery import BatteryGuard
from .fsm import IllegalTransition, MissionFSM, State
from .journal import Journal
from .plan import Plan, Point, PointsTable, Step


# ---------------- 执行侧契约 ----------------


@dataclass
class NavResult:
    ok: bool
    message: str = ""
    elapsed: float = 0.0
    recovery_count: int = 0
    distance: float = 0.0


@dataclass
class ActionResult:
    ok: bool
    message: str = ""


class Navigator(Protocol):
    def goto(self, target: Point, *, timeout: float, cancel: Callable[[], bool]) -> NavResult: ...


class ActionExecutor(Protocol):
    def execute(self, step: Step, *, cancel: Callable[[], bool]) -> ActionResult: ...


@dataclass
class RunConfig:
    max_step_retries: int = 1
    stop_on_step_failure: bool = False     # False = 跳过失败点继续，True = 整单中止
    nav_timeout_sec: float = 120.0
    charge_timeout_sec: float = 900.0      # 充电等待上限，超时按中止处理
    charge_poll_steps: int = 600


@dataclass
class RunReport:
    mission_id: str = ""
    state: State = State.IDLE
    completed: int = 0
    skipped: int = 0
    total: int = 0
    charge_events: int = 0
    stopped_at_index: int | None = None
    reason: str = ""
    step_log: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "mission_id": self.mission_id,
            "state": self.state.name,
            "completed": self.completed,
            "skipped": self.skipped,
            "total": self.total,
            "charge_events": self.charge_events,
            "stopped_at_index": self.stopped_at_index,
            "reason": self.reason,
            "steps": self.step_log,
        }


class MissionRunner:
    def __init__(
        self,
        plan: Plan,
        points: PointsTable,
        navigator: Navigator,
        executor: ActionExecutor,
        journal: Journal,
        *,
        guard: BatteryGuard | None = None,
        battery_provider: Callable[[], float] | None = None,
        dock: Callable[[], bool] | None = None,
        config: RunConfig | None = None,
        clock: Callable[[], float] | None = None,
    ):
        self.plan = plan
        self.points = points
        self.nav = navigator
        self.exec = executor
        self.journal = journal
        self.guard = guard
        self.battery_provider = battery_provider
        self.dock = dock
        self.cfg = config or RunConfig()
        self.fsm = MissionFSM(plan.mission_id, clock=clock)
        self.report = RunReport(mission_id=plan.mission_id, total=len(plan.steps))
        self._cancel = False

    # ---------------- 取消 ----------------

    def request_cancel(self) -> None:
        """由 Action 的 cancel 回调调用；当前 step 的 cancel 谓词会看到它。"""
        self._cancel = True
        self.fsm.request_cancel()

    def _is_canceled(self) -> bool:
        return self._cancel

    # ---------------- 主流程 ----------------

    def run(self, *, start_index: int = 0) -> RunReport:
        self.journal.append(
            "mission_started",
            mission_id=self.plan.mission_id,
            total=len(self.plan.steps),
            start_index=start_index,
            map_fingerprint=self.plan.map_fingerprint,
        )
        try:
            self.fsm.start()
        except IllegalTransition as exc:
            return self._finish(reason=str(exc))

        for step in self.plan.steps[start_index:]:
            if self._is_canceled():
                self._transition(self.fsm.cancel, "canceled before step")
                break

            if not self._battery_gate(step.index):
                # 充电窗口内被取消 / 超时，_battery_gate 已经写过日志
                break

            ok, skipped = self._run_step(step)
            if skipped:
                self.report.skipped += 1
            elif ok:
                self.report.completed += 1
            if self.fsm.is_terminal:
                break

        if not self.fsm.is_terminal:
            if self.report.completed + self.report.skipped >= len(self.plan.steps) - start_index:
                self._transition(self.fsm.succeed, "all steps handled")
            else:
                self._transition(self.fsm.abort, "mission ended without reaching all steps")

        return self._finish()

    def _run_step(self, step: Step) -> tuple[bool, bool]:
        """返回 (成功, 被跳过)。"""
        point = self.points.get(step.point_id)
        self.journal.append(
            "step_started",
            step_index=step.index,
            point_id=step.point_id,
            action=step.action,
            x=point.x,
            y=point.y,
        )
        attempt = 0
        while True:
            attempt += 1
            nav = self.nav.goto(point, timeout=self.cfg.nav_timeout_sec, cancel=self._is_canceled)
            if self._is_canceled():
                self.journal.append("step_canceled", step_index=step.index, point_id=step.point_id)
                self.report.stopped_at_index = step.index
                self._transition(self.fsm.cancel, f"canceled during nav to {step.point_id}")
                return False, False

            if not nav.ok:
                self.journal.append(
                    "nav_failed",
                    step_index=step.index,
                    point_id=step.point_id,
                    attempt=attempt,
                    message=nav.message,
                    recovery_count=nav.recovery_count,
                )
                if attempt <= self.cfg.max_step_retries:
                    continue
                return self._step_failed(step, f"nav failed: {nav.message}", nav.elapsed)

            act = self.exec.execute(step, cancel=self._is_canceled)
            if self._is_canceled():
                self.journal.append("step_canceled", step_index=step.index, point_id=step.point_id)
                self.report.stopped_at_index = step.index
                self._transition(self.fsm.cancel, f"canceled during action at {step.point_id}")
                return False, False

            if not act.ok:
                self.journal.append(
                    "action_failed",
                    step_index=step.index,
                    point_id=step.point_id,
                    attempt=attempt,
                    message=act.message,
                )
                if attempt <= self.cfg.max_step_retries:
                    continue
                return self._step_failed(step, f"action failed: {act.message}", nav.elapsed)

            self.journal.append(
                "step_succeeded",
                step_index=step.index,
                point_id=step.point_id,
                action=step.action,
                nav_elapsed=round(nav.elapsed, 3),
                distance=round(nav.distance, 3),
                recovery_count=nav.recovery_count,
            )
            self.report.step_log.append(
                {
                    "index": step.index,
                    "point_id": step.point_id,
                    "action": step.action,
                    "ok": True,
                    "attempts": attempt,
                    "distance": round(nav.distance, 3),
                }
            )
            return True, False

    def _step_failed(self, step: Step, reason: str, elapsed: float) -> tuple[bool, bool]:
        self.report.step_log.append(
            {
                "index": step.index,
                "point_id": step.point_id,
                "action": step.action,
                "ok": False,
                "reason": reason,
            }
        )
        if self.cfg.stop_on_step_failure:
            self.journal.append("step_failed", step_index=step.index, reason=reason)
            self.report.stopped_at_index = step.index
            self._transition(self.fsm.abort, f"step {step.index} failed: {reason}")
            return False, False
        self.journal.append("step_skipped", step_index=step.index, reason=reason)
        return False, True

    # ---------------- 电量门禁 ----------------

    def _battery_gate(self, step_index: int) -> bool:
        """返回 True 表示可以继续执行这一步。"""
        if self.guard is None or self.battery_provider is None:
            return True
        pct = self.battery_provider()
        action = self.guard.update(pct, charging=False, docked=False)
        if action is not ChargeAction.STOP_AND_DOCK:
            if action is ChargeAction.RESUME:
                self._resume_to_running("battery recovered")
            return True

        self.journal.append(
            "charge_triggered",
            step_index=step_index,
            battery=round(pct, 2),
            low_percent=self.guard.low_percent,
        )
        self.report.charge_events += 1
        self._transition(self.fsm.pause_for_charge, f"battery {pct:.1f}% below {self.guard.low_percent}%")

        if self.dock is not None:
            self.guard.on_dock_started()
            docked = self.dock()
            self.journal.append("dock_attempt", ok=docked, battery=round(pct, 2))
            if docked:
                self.guard.on_dock_reached(docked=True)
            else:
                self.guard.on_dock_failed()

        for _ in range(self.cfg.charge_poll_steps):
            if self._is_canceled():
                self._transition(self.fsm.cancel, "canceled while charging")
                return False
            pct2 = self.battery_provider()
            act2 = self.guard.update(pct2, charging=True, docked=True)
            if act2 is ChargeAction.RESUME:
                self.journal.append("charge_finished", battery=round(pct2, 2), step_index=step_index)
                self._resume_to_running(f"battery recovered to {pct2:.1f}%")
                return True
        self.journal.append("charge_timeout", step_index=step_index)
        self._transition(self.fsm.abort, f"charging timeout after {self.cfg.charge_poll_steps} polls")
        return False

    def _resume_to_running(self, reason: str) -> None:
        """PAUSED_FOR_CHARGE -> RESUMED -> RUNNING，两步都落日志。"""
        if self.fsm.state is State.PAUSED_FOR_CHARGE:
            self._transition(self.fsm.resume, reason)
        if self.fsm.state is State.RESUMED:
            self._transition(self.fsm.step_done, "back to running")

    # ---------------- 收尾 ----------------

    def _transition(self, fn: Callable[..., State], reason: str) -> None:
        try:
            fn(reason)
        except IllegalTransition:
            # 终态之后又来一个事件，应当被拦下；这里吞掉并留痕，不让上层崩
            self.journal.append("illegal_transition", attempted=reason, current=self.fsm.state.name)

    def _finish(self, reason: str = "") -> RunReport:
        self.report.state = self.fsm.state
        self.report.reason = reason or self.fsm.reason
        self.journal.append(
            "mission_finished",
            state=self.fsm.state.name,
            reason=self.report.reason,
            completed=self.report.completed,
            skipped=self.report.skipped,
            charge_events=self.report.charge_events,
        )
        self.journal.checkpoint(
            state=self.fsm.state.name,
            completed=self.report.completed,
            skipped=self.report.skipped,
            trace=list(self.fsm.trace()),
        )
        return self.report

"""ROS 2 巡检任务执行栈 —— 核心逻辑（纯 Python，不 import rclpy）。

分两层：
- 本包（``inspection_mission``）：地图、A*、计划校验、终态机、串行队列、电量、
  日志、执行器。全部可以脱离 ROS 直接 pytest。
- ``inspection_mission/nodes/``：rclpy 节点，只做「ROS 接口 ↔ 本包 API」的翻译，
  不放业务判断。

这样做的直接好处：真机上最难复现的几条路径（导航失败重试、动作失败跳过、
低电量中断续航、执行中被取消、断电后断点续跑）都能在 CI 里跑。
"""

from .astar import astar, path_length, simplify
from .battery import Action as ChargeAction
from .battery import BatteryGuard, ChargeState
from .fsm import TERMINAL, TRANSITIONS, IllegalTransition, MissionFSM, State
from .grid import Grid
from .journal import Journal
from .plan import (
    ACTION_TYPES,
    Plan,
    PlanError,
    Point,
    PointsTable,
    Step,
    parse,
    replan_from,
    validate,
)
from .queue import BusyError, GoalQueue, SerialExecutor, SingleWriter
from .runner import ActionResult, MissionRunner, NavResult, RunConfig, RunReport

__version__ = "0.1.0"

__all__ = [
    "ACTION_TYPES",
    "BusyError",
    "BatteryGuard",
    "ChargeAction",
    "ChargeState",
    "Grid",
    "GoalQueue",
    "IllegalTransition",
    "Journal",
    "MissionFSM",
    "MissionRunner",
    "NavResult",
    "ActionResult",
    "Plan",
    "PlanError",
    "Point",
    "PointsTable",
    "RunConfig",
    "RunReport",
    "SerialExecutor",
    "SingleWriter",
    "State",
    "Step",
    "TERMINAL",
    "TRANSITIONS",
    "astar",
    "parse",
    "path_length",
    "replan_from",
    "simplify",
    "validate",
    "__version__",
]

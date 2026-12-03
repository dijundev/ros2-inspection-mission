"""mission_manager：RunMission Action 的服务端。

职责边界（很重要，写在这里是为了防止以后有人往这个文件里塞业务逻辑）：
- 只做 ROS 接口翻译：goal → 校验后的 Plan → MissionRunner → feedback/result
- 不做规划，不做检测，不做电量判断——那些都在核心包里
- 状态发布会从 journal 读，而不是从内存读，这样「进程重启」和「任务运行中」
  看到的是同一份事实
"""

from __future__ import annotations

from pathlib import Path

import rclpy
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from sensor_msgs.msg import BatteryState

from inspection_interfaces.action import RunMission
from inspection_interfaces.msg import MissionStatus
from inspection_interfaces.srv import ValidateMission

from ..battery import BatteryGuard
from ..fsm import State
from ..grid import Grid
from ..journal import Journal
from ..plan import PointsTable, parse, validate
from ..runner import MissionRunner, RunConfig
from .action_executor import InspectionActionExecutor
from .nav2_adapter import Nav2Navigator


class MissionManager(Node):
    def __init__(self) -> None:
        super().__init__("mission_manager")

        self.declare_parameter("points_file", "")
        self.declare_parameter("map_fingerprint", "")
        self.declare_parameter("map_file", "")
        self.declare_parameter("journal_root", str(Path.home() / ".ros" / "inspection_runs"))
        self.declare_parameter("navigate_action", "/navigate_to_pose")
        self.declare_parameter("battery_topic", "/battery/state")
        self.declare_parameter("max_step_retries", 1)
        self.declare_parameter("stop_on_step_failure", False)
        self.declare_parameter("low_battery_percent", 25.0)
        self.declare_parameter("resume_battery_percent", 80.0)
        self.declare_parameter("require_real_nav2", True)

        self.cfg = RunConfig(
            max_step_retries=int(self.get_parameter("max_step_retries").value),
            stop_on_step_failure=bool(self.get_parameter("stop_on_step_failure").value),
        )
        self._journal_root = Path(str(self.get_parameter("journal_root").value))
        self._map_fp = self._resolve_map_fingerprint()
        self._table = self._load_points()
        self._battery_percent = 100.0
        self._runner: MissionRunner | None = None
        self._active_journal: Journal | None = None

        cb = ReentrantCallbackGroup()

        self._nav = None
        if bool(self.get_parameter("require_real_nav2").value):
            self._nav = Nav2Navigator(
                self, action_name=str(self.get_parameter("navigate_action").value)
            )
        self._executor_impl = InspectionActionExecutor(self)

        self._status_pub = self.create_publisher(MissionStatus, "/mission/status", 10)
        self.create_subscription(
            BatteryState,
            str(self.get_parameter("battery_topic").value),
            self._on_battery,
            10,
            callback_group=cb,
        )

        self._action_server = ActionServer(
            self,
            RunMission,
            "run_mission",
            execute_callback=self._execute,
            goal_callback=self._on_goal,
            cancel_callback=self._on_cancel,
            callback_group=cb,
        )
        self._validate_srv = self.create_service(
            ValidateMission, "validate_mission", self._on_validate, callback_group=cb
        )

        self.create_timer(0.5, self._publish_status, callback_group=cb)
        self.get_logger().info(
            f"mission_manager ready: points={len(self._table)} map={self._map_fp or 'unset'}"
        )

    # ---------------- 参数与订阅 ----------------

    def _resolve_map_fingerprint(self) -> str:
        """指纹来源：显式 map_fingerprint 优先，否则从 map_file 现算。

        从文件现算是默认路径——指纹必须由地图自己生成，人手抄一遍就是留后门。
        """
        explicit = str(self.get_parameter("map_fingerprint").value).strip()
        if explicit:
            return explicit
        map_file = str(self.get_parameter("map_file").value).strip()
        if not map_file:
            self.get_logger().warn(
                "map_fingerprint / map_file 均未设置：带指纹的计划都会被拒绝"
            )
            return ""
        grid = Grid.from_ascii(Path(map_file).read_text(encoding="utf-8"))
        fp = grid.fingerprint()
        self.get_logger().info(f"map fingerprint from {map_file}: {fp}")
        return fp

    def _load_points(self) -> PointsTable:
        path = str(self.get_parameter("points_file").value)
        if not path:
            self.get_logger().warn("points_file 未设置：所有计划都会被点位白名单拒绝")
            return PointsTable([])
        text = Path(path).read_text(encoding="utf-8")
        table = PointsTable.from_json(text)
        self.get_logger().info(f"loaded {len(table)} points from {path}")
        return table

    def _on_battery(self, msg) -> None:
        pct = float(getattr(msg, "percentage", 0.0))
        # sensor_msgs/BatteryState 约定是 0..1，也兼容已经是百分比的上游
        self._battery_percent = pct if pct > 1.0 else pct * 100.0

    # ---------------- 校验服务 ----------------

    def _on_validate(self, request, response):
        ok, errors, normalized = validate(request.plan_json, self._table, self._map_fp)
        response.ok = ok
        response.errors = errors
        response.normalized_json = normalized
        if not ok:
            self.get_logger().warn(f"plan rejected: {errors[:3]}")
        return response

    # ---------------- Action ----------------

    def _on_goal(self, goal_request) -> GoalResponse:
        if self._runner is not None and not self._runner.fsm.is_terminal:
            self.get_logger().warn("reject goal: another mission is running")
            return GoalResponse.REJECT
        ok, errors, _ = validate(goal_request.plan_json, self._table, self._map_fp)
        if not ok:
            self.get_logger().warn(f"reject goal: {errors[:3]}")
            return GoalResponse.REJECT
        return GoalResponse.ACCEPT

    def _on_cancel(self, goal_handle) -> CancelResponse:
        if self._runner is not None:
            self._runner.request_cancel()
            self.get_logger().info("cancel requested")
        return CancelResponse.ACCEPT

    def _execute(self, goal_handle):
        ok, errors, normalized = validate(goal_handle.request.plan_json, self._table, self._map_fp)
        result = RunMission.Result()
        if not ok:
            result.completed = False
            result.summary = "plan rejected: " + "; ".join(errors[:5])
            goal_handle.abort()
            return result

        from ..plan import parse

        plan = parse(normalized)
        journal = Journal(self._journal_root, plan.mission_id)
        self._active_journal = journal

        if goal_handle.request.resume:
            start_index = journal.resume_index(len(plan))
            self.get_logger().info(f"resume mission at step {start_index}")
        else:
            start_index = 0

        if self._nav is None:
            result.completed = False
            result.summary = "nav2 adapter disabled (require_real_nav2=false)"
            goal_handle.abort()
            return result

        runner = MissionRunner(
            plan,
            self._table,
            self._nav,
            self._executor_impl,
            journal,
            guard=BatteryGuard(
                low_percent=float(self.get_parameter("low_battery_percent").value),
                resume_percent=float(self.get_parameter("resume_battery_percent").value),
            ),
            battery_provider=lambda: self._battery_percent,
            dock=self._dock,
            config=self.cfg,
        )
        self._runner = runner
        report = runner.run(start_index=start_index)
        self._runner = None

        result.completed = report.state is State.SUCCEEDED
        result.completed_steps = report.completed
        result.skipped_steps = report.skipped
        result.summary = report.reason or report.state.name

        if report.state is State.SUCCEEDED:
            goal_handle.succeed()
        elif report.state is State.CANCELED:
            goal_handle.canceled()
        else:
            goal_handle.abort()
        journal.close()
        return result

    def _dock(self) -> bool:
        """回充对接。真机上这里调的是底盘服务；仿真里返回不可用，让任务按超时收尾。"""
        self.get_logger().warn("dock requested but no dock driver configured")
        return False

    # ---------------- 状态发布 ----------------

    def _publish_status(self) -> None:
        journal = self._active_journal
        msg = MissionStatus()
        msg.stamp = self.get_clock().now().to_msg()
        msg.battery_percent = float(self._battery_percent)
        if journal is None:
            return
        cps = journal.events("checkpoint")
        if not cps:
            return
        cp = cps[-1].data
        msg.mission_id = journal.mission_id
        msg.state = _STATE_MAP.get(str(cp.get("state", "IDLE")), MissionStatus.STATE_IDLE)
        msg.completed_steps = int(cp.get("completed", 0))
        msg.message = f"charge_events={cp.get('charge_events', 0)}"
        self._status_pub.publish(msg)


_STATE_MAP = {
    "IDLE": MissionStatus.STATE_IDLE,
    "RUNNING": MissionStatus.STATE_RUNNING,
    "SUCCEEDED": MissionStatus.STATE_SUCCEEDED,
    "ABORTED": MissionStatus.STATE_ABORTED,
    "CANCELED": MissionStatus.STATE_CANCELED,
    "REJECTED": MissionStatus.STATE_REJECTED,
    "PAUSED_FOR_CHARGE": MissionStatus.STATE_PAUSED_FOR_CHARGE,
    "RESUMED": MissionStatus.STATE_RESUMED,
}


def main() -> None:
    rclpy.init()
    node = MissionManager()
    executor = MultiThreadedExecutor(num_threads=4)
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()

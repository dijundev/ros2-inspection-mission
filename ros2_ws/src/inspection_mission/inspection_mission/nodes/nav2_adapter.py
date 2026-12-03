"""Nav2 适配层：把本项目的 ``Navigator`` 契约翻译成 Nav2 的 NavigateToPose。

这一层存在的意义是把 Nav2 的细节挡在外面：
- 上层只想要 ``NavResult(ok, message, elapsed, recovery_count, distance)``；
- Nav2 那边是 ``NavigateToPose`` 的 goal / feedback / result，还有 behavior tree 的恢复；
- 中间还夹着坐标系（map 边框、雷达、里程计）和超时重试。

真机上最容易被忽略的一件事：**cancel 必须等到达 CANCELED 状态才能往下走**，
否则下一个 goal 会被 Nav2 拒掉。
"""

from __future__ import annotations

import math
import time
from typing import Callable

from ..plan import Point
from ..runner import NavResult


class Nav2Navigator:
    """实现 ``runner.Navigator`` 协议。"""

    def __init__(self, node, *, action_name: str = "/navigate_to_pose", map_frame: str = "map"):
        from action_msgs.msg import GoalStatus
        from nav2_msgs.action import NavigateToPose
        from rclpy.action import ActionClient

        self._node = node
        self._NavAction = NavigateToPose
        self._Status = GoalStatus
        self._map_frame = map_frame
        self._client = ActionClient(node, NavigateToPose, action_name)
        self._last_result = None

    def wait_for_server(self, timeout: float = 10.0) -> bool:
        return self._client.wait_for_server(timeout_sec=timeout)

    # ---------------- 协议实现 ----------------

    def goto(self, target: Point, *, timeout: float, cancel: Callable[[], bool]) -> NavResult:
        from rclpy.duration import Duration
        from tf_transformations import quaternion_from_euler  # type: ignore

        if cancel():
            return NavResult(ok=False, message="canceled before dispatch")

        goal = self._NavAction.Goal()
        goal.pose.header.frame_id = self._map_frame
        goal.pose.header.stamp = self._node.get_clock().now().to_msg()
        goal.pose.pose.position.x = float(target.x)
        goal.pose.pose.position.y = float(target.y)
        qx, qy, qz, qw = quaternion_from_euler(0.0, 0.0, float(target.yaw))
        goal.pose.pose.orientation.x = qx
        goal.pose.pose.orientation.y = qy
        goal.pose.pose.orientation.z = qz
        goal.pose.pose.orientation.w = qw

        t0 = time.monotonic()
        send_future = self._client.send_goal_async(goal, feedback_callback=self._on_feedback)
        self._node.spin_until_future_complete(send_future, timeout_sec=min(timeout, 10.0))
        handle = send_future.result()
        if handle is None or not handle.accepted:
            return NavResult(ok=False, message="goal rejected by Nav2")

        deadline = t0 + timeout
        while time.monotonic() < deadline:
            if cancel():
                # 取消必须收敛：发 cancel 后继续等 result，最多再等 5 秒
                handle.cancel_goal_async()
                stop = time.monotonic() + 5.0
                while time.monotonic() < stop:
                    if handle.status == self._Status.STATUS_CANCELED:
                        break
                    self._node.get_clock().sleep_for(Duration(seconds=0.1))
                return NavResult(ok=False, message="canceled", elapsed=time.monotonic() - t0)
            if handle.status in (
                self._Status.STATUS_SUCCEEDED,
                self._Status.STATUS_ABORTED,
                self._Status.STATUS_CANCELED,
            ):
                break
            self._node.get_clock().sleep_for(Duration(seconds=0.1))

        elapsed = time.monotonic() - t0
        if handle.status != self._Status.STATUS_SUCCEEDED:
            return NavResult(
                ok=False,
                message=f"nav ended with status {handle.status}",
                elapsed=elapsed,
                recovery_count=self._last_recovery,
            )
        return NavResult(
            ok=True,
            message="reached",
            elapsed=elapsed,
            distance=self._last_distance,
            recovery_count=self._last_recovery,
        )

    # ---------------- feedback ----------------

    _last_distance: float = math.inf
    _last_recovery: int = 0

    def _on_feedback(self, feedback_msg) -> None:
        fb = feedback_msg.feedback
        self._last_distance = float(getattr(fb, "distance_remaining", math.inf))
        # Nav2 在触发恢复行为时会重置距离，这里用「距离突然变大」粗判一次恢复
        rec = int(getattr(fb, "number_of_recoveries", 0))
        if rec:
            self._last_recovery = rec

"""fake_nav_server：一个假的 Nav2 NavigateToPose 服务端。

为什么需要它：这台机器上没有真车、也不一定想每次都起 Gazebo。但「Nav2 通了没」
这件事本身会掩盖大量集成问题（goal 被拒、cancel 不收、tf 缺失）。所以这里用
**同一份 A* 代码** 顶替 Nav2，接口完全一样：上层 MissionManager 无感知。

于是：
- 有 Gazebo 时，launch 里把 nav2 换成本节点 → 整条链先跑通；
- 换回真 Nav2 只需要改一个 launch 参数（navigate_action 不变）。
"""

from __future__ import annotations

import threading

import rclpy
from nav_msgs.msg import Odometry, Path
from nav2_msgs.action import NavigateToPose
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.duration import Duration
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node

from ..astar import astar
from ..grid import Cell, Grid


DEFAULT_MAP = """
#############################
#...........................#
#..####.......####..........#
#..#...........#............#
#..#...........#....###.....#
#...............#....#......#
#....####.......#....#......#
#.......#............#......#
#.......#....####...........#
#.......#...................#
#############################
"""


class FakeNavServer(Node):
    def __init__(self) -> None:
        super().__init__("fake_nav_server")
        self.declare_parameter("map_ascii", DEFAULT_MAP)
        self.declare_parameter("map_file", "")             # 非空则覆盖 map_ascii，便于与 bringup 共用一份地图
        self.declare_parameter("resolution", 0.5)          # 米/格
        self.declare_parameter("speed", 0.4)               # 米/秒
        self.declare_parameter("publish_period", 0.1)

        map_file = str(self.get_parameter("map_file").value).strip()
        if map_file:
            from pathlib import Path

            ascii_map = Path(map_file).read_text(encoding="utf-8")
        else:
            ascii_map = str(self.get_parameter("map_ascii").value)

        self._grid = Grid.from_ascii(ascii_map)
        self._res = float(self.get_parameter("resolution").value)
        self._speed = float(self.get_parameter("speed").value)
        self._pos: Cell = (1, 1)
        self._lock = threading.Lock()

        self._cancel = False

        self._odom_pub = self.create_publisher(Odometry, "/odom", 10)
        self._path_pub = self.create_publisher(Path, "/fake_nav/path", 10)
        self.create_timer(float(self.get_parameter("publish_period").value), self._publish_odom)
        self._server = ActionServer(
            self,
            NavigateToPose,
            "navigate_to_pose",
            execute_callback=self._execute,
            goal_callback=lambda _goal: GoalResponse.ACCEPT,
            cancel_callback=self._on_cancel,
            callback_group=ReentrantCallbackGroup(),
        )
        self.get_logger().info(f"fake_nav_server ready on {self._grid.width}x{self._grid.height} grid")

    # ---------------- 坐标换算 ----------------

    def _to_cell(self, x: float, y: float) -> Cell:
        return (int(round(x / self._res)), int(round(y / self._res)))

    def _to_world(self, cell: Cell) -> tuple[float, float]:
        return (cell[0] * self._res, cell[1] * self._res)

    # ---------------- Action ----------------

    def _on_cancel(self, _goal_handle) -> CancelResponse:
        self._cancel = True
        return CancelResponse.ACCEPT

    def _execute(self, goal_handle):
        self._cancel = False
        pose = goal_handle.request.pose.pose.position
        target = self._to_cell(float(pose.x), float(pose.y))
        with self._lock:
            start = self._pos
        path = astar(self._grid, start, target, diagonal=False)
        result = NavigateToPose.Result()

        if path is None:
            self.get_logger().warn(f"no path {start} -> {target}")
            goal_handle.abort()
            return result

        self._publish_path(path)
        feedback = NavigateToPose.Feedback()
        total = max(len(path) - 1, 1)

        for i, cell in enumerate(path):
            if self._cancel:
                goal_handle.canceled()
                return result
            with self._lock:
                self._pos = cell
            feedback.distance_remaining = float((total - i) * self._res)
            feedback.number_of_recoveries = 0
            goal_handle.publish_feedback(feedback)
            # 用 sleep 模拟行进；真 Nav2 这里是控制器在跑
            self.get_clock().sleep_for(Duration(seconds=self._res / self._speed))

        goal_handle.succeed()
        return result

    # ---------------- 可视化 ----------------

    def _publish_path(self, path: list[Cell]) -> None:
        from geometry_msgs.msg import PoseStamped

        msg = Path()
        msg.header.frame_id = "map"
        msg.header.stamp = self.get_clock().now().to_msg()
        for cell in path:
            ps = PoseStamped()
            ps.header = msg.header
            x, y = self._to_world(cell)
            ps.pose.position.x = x
            ps.pose.position.y = y
            ps.pose.orientation.w = 1.0
            msg.poses.append(ps)
        self._path_pub.publish(msg)

    def _publish_odom(self) -> None:
        with self._lock:
            x, y = self._to_world(self._pos)
        msg = Odometry()
        msg.header.frame_id = "map"
        msg.child_frame_id = "base_link"
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.pose.pose.position.x = x
        msg.pose.pose.position.y = y
        msg.pose.pose.orientation.w = 1.0
        self._odom_pub.publish(msg)


def main() -> None:
    rclpy.init()
    node = FakeNavServer()
    executor = MultiThreadedExecutor(num_threads=3)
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

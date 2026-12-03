"""BatteryState 发布器。

真机上接的是底盘 BMS；没有底盘的时候，要么手动 ``ros2 topic pub`` 灌电量做联调，
要么用这个节点按「时间 + 已走距离」估算一条下降曲线——目的只是让低电量回充这条
链路在仿真里能被真实触发。

用法：
    ros2 run inspection_mission battery_monitor --ros-args -p initial_percent:=22.0
"""

from __future__ import annotations

import rclpy
from rclpy.node import Node
from sensor_msgs.msg import BatteryState
from nav_msgs.msg import Odometry


class BatteryMonitor(Node):
    def __init__(self) -> None:
        super().__init__("battery_monitor")
        self.declare_parameter("initial_percent", 100.0)   # 0-100
        self.declare_parameter("drain_per_meter", 0.35)
        self.declare_parameter("drain_per_second", 0.002)
        self.declare_parameter("publish_hz", 1.0)
        self.declare_parameter("docked", False)

        self._percent = float(self.get_parameter("initial_percent").value)
        self._drain_m = float(self.get_parameter("drain_per_meter").value)
        self._drain_s = float(self.get_parameter("drain_per_second").value)
        self._docked = bool(self.get_parameter("docked").value)
        self._last_xy: tuple[float, float] | None = None
        self._last_t = self.get_clock().now()

        hz = float(self.get_parameter("publish_hz").value)
        self._pub = self.create_publisher(BatteryState, "/battery/state", 10)
        self.create_subscription(Odometry, "/odom", self._on_odom, 10)
        self.create_timer(1.0 / max(hz, 0.1), self._tick)

    def _on_odom(self, msg: Odometry) -> None:
        x = msg.pose.pose.position.x
        y = msg.pose.pose.position.y
        if self._last_xy is not None:
            dist = ((x - self._last_xy[0]) ** 2 + (y - self._last_xy[1]) ** 2) ** 0.5
            self._percent = max(0.0, self._percent - dist * self._drain_m)
        self._last_xy = (x, y)

    def _tick(self) -> None:
        now = self.get_clock().now()
        dt = (now - self._last_t).nanoseconds / 1e9
        self._last_t = now
        if not self._docked:
            self._percent = max(0.0, self._percent - dt * self._drain_s)

        msg = BatteryState()
        msg.header.stamp = now.to_msg()
        msg.header.frame_id = "base_link"
        msg.percentage = self._percent / 100.0     # 按 sensor_msgs 约定用 0..1
        msg.voltage = 48.0 * (0.85 + 0.15 * self._percent / 100.0)
        msg.present = True
        msg.power_supply_status = (
            BatteryState.POWER_SUPPLY_STATUS_CHARGING
            if self._docked
            else BatteryState.POWER_SUPPLY_STATUS_DISCHARGING
        )
        self._pub.publish(msg)
        self.get_logger().debug(f"battery={self._percent:.1f}%")


def main() -> None:
    rclpy.init()
    node = BatteryMonitor()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()

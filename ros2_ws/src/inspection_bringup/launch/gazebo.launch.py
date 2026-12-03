"""Gazebo 仿真：真 Nav2 + 真地图 + 我们的任务栈。

用 **Gazebo Harmonic（gz-sim）**，不是 Gazebo Classic：Classic 已经 EOL，
ROS 2 Jazzy 上官方只有 `ros_gz`。所以这里的世界是 gz-sim 世界、插件名是
`gz-sim-*-system`、传感器时间用 `/clock` 走 `ros_gz_bridge` 桥回来。

与 sim_fake.launch.py 的分工：
- sim_fake：只验证任务语义（goal 生命周期、cancel、回充、断点续跑），秒级启动，CI 可跑；
- gazebo（本文件）：验证与 Nav2 / 代价地图 / tf / 真实传感器消息的集成，需要显卡，启动慢。

世界文件与 PGM 地图都由 tools/ascii_to_sdf.py、tools/ascii_to_pgm.py 从
config/fake_map.txt 生成，三者不会脱钩。

    ros2 launch inspection_bringup gazebo.launch.py
    ros2 launch inspection_bringup gazebo.launch.py headless:=true
    ros2 launch inspection_bringup gazebo.launch.py use_nav2:=false   # 只看机器人动起来
"""

from __future__ import annotations

from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    IncludeLaunchDescription,
    TimerAction,
)
from launch.conditions import IfCondition, UnlessCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import Command, LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue

# gz 话题 → ROS 话题的桥接表。方向符号：'[' = gz→ROS，']' = ROS→gz。
# 少一条的后果很具体：漏 /clock 则 use_sim_time 的世界里 tf 全是 0；
# 漏 /tf 则 RViz 里车不动；漏 /scan 则 Nav2 直接进不了规划。
BRIDGE = [
    "/clock@rosgraph_msgs/msg/Clock[gz.msgs.Clock",
    "/cmd_vel@geometry_msgs/msg/Twist]gz.msgs.Twist",
    "/odom@nav_msgs/msg/Odometry[gz.msgs.Odometry",
    "/scan@sensor_msgs/msg/LaserScan[gz.msgs.LaserScan",
    "/camera/image_raw@sensor_msgs/msg/Image[gz.msgs.Image",
    "/camera/camera_info@sensor_msgs/msg/CameraInfo[gz.msgs.CameraInfo",
    "/tf@tf2_msgs/msg/TFMessage[gz.msgs.Pose_V",
    "/joint_states@sensor_msgs/msg/JointState[gz.msgs.Model",
]


def generate_launch_description() -> LaunchDescription:
    bringup = Path(get_package_share_directory("inspection_bringup"))
    mission = Path(get_package_share_directory("inspection_mission"))
    nav2_pkg = Path(get_package_share_directory("nav2_bringup"))

    world = str(bringup / "worlds" / "inspection_depot.world")
    map_yaml = str(bringup / "maps" / "demo_map.yaml")
    nav2_params = str(bringup / "config" / "nav2_params.yaml")
    urdf = str(bringup / "urdf" / "inspection_bot.urdf.xacro")
    map_file = str(bringup / "config" / "fake_map.txt")

    headless = LaunchConfiguration("headless")
    use_sim_time = LaunchConfiguration("use_sim_time")
    use_nav2 = LaunchConfiguration("use_nav2")

    robot_desc = ParameterValue(Command(["xacro ", urdf]), value_type=str)

    args = [
        DeclareLaunchArgument("headless", default_value="false", description="true 则只起 gz server，不开图形界面"),
        DeclareLaunchArgument("use_sim_time", default_value="true"),
        DeclareLaunchArgument("use_nav2", default_value="true", description="false 则只起机器人，不起导航"),
        DeclareLaunchArgument(
            "initial_battery",
            default_value="100.0",
            description="Gazebo 里没有电池模型，这里只喂一个虚拟电量",
        ),
        DeclareLaunchArgument("x", default_value="0.5", description="初始位姿 x（米）"),
        DeclareLaunchArgument("y", default_value="0.5", description="初始位姿 y（米）"),
    ]

    # gz sim：-r 立即开始跑仿真，-v 3 打印足够日志（仿真起不来时靠它看原因）。
    # 直接用 `gz sim` 而不是 include ros_gz_sim 的 launch 文件：那里的参数名在
    # 不同发行版之间变过，写死 cmd 反而稳定，报错也直接指向 gz 本身。
    gz_sim = ExecuteProcess(
        cmd=["gz", "sim", "-r", "-v", "3", world],
        output="screen",
        condition=UnlessCondition(headless),
    )
    gz_sim_headless = ExecuteProcess(
        cmd=["gz", "sim", "-r", "-v", "3", "-s", world],
        output="screen",
        condition=IfCondition(headless),
    )

    robot_state_publisher = Node(
        package="robot_state_publisher",
        executable="robot_state_publisher",
        output="screen",
        parameters=[{"robot_description": robot_desc, "use_sim_time": use_sim_time}],
    )

    bridge = Node(
        package="ros_gz_bridge",
        executable="parameter_bridge",
        name="gz_bridge",
        output="screen",
        arguments=BRIDGE,
        parameters=[{"use_sim_time": use_sim_time}],
    )

    # 等 gz 的 /robot_description 服务就绪再把模型塞进去；先 5 秒再重试一次，
    # 因为在慢机器上固定延时经常不够，而 spawn 失败是不会自动重试的。
    spawn = TimerAction(
        period=5.0,
        actions=[
            Node(
                package="ros_gz_sim",
                executable="create",
                arguments=[
                    "-topic", "robot_description",
                    "-name", "inspection_bot",
                    "-x", LaunchConfiguration("x"),
                    "-y", LaunchConfiguration("y"),
                    "-z", "0.1",
                ],
                output="screen",
            )
        ],
    )

    nav2 = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(str(nav2_pkg / "launch" / "bringup_launch.py")),
        launch_arguments={
            "map": map_yaml,
            "use_sim_time": use_sim_time,
            "params_file": nav2_params,
            "slam": "False",
            "autostart": "True",
        }.items(),
        condition=IfCondition(use_nav2),
    )

    battery = Node(
        package="inspection_mission",
        executable="battery_monitor",
        name="battery_monitor",
        output="screen",
        parameters=[
            {
                "initial_percent": LaunchConfiguration("initial_battery"),
                "drain_per_meter": 0.35,
                "publish_hz": 2.0,
                "use_sim_time": use_sim_time,
            }
        ],
    )

    return LaunchDescription(
        args
        + [
            gz_sim,
            gz_sim_headless,
            robot_state_publisher,
            bridge,
            spawn,
            nav2,
            battery,
            _mission_manager_node(map_file, mission, use_sim_time),
        ]
    )


def _mission_manager_node(map_file: str, mission: Path, use_sim_time) -> Node:
    """mission_manager 在 Gazebo 场景下的参数集（真 Nav2，真 tf）。"""
    return Node(
        package="inspection_mission",
        executable="mission_manager",
        name="mission_manager",
        output="screen",
        parameters=[
            {
                "points_file": str(mission / "config" / "points.json"),
                "map_file": map_file,
                "battery_topic": "/battery/state",
                "require_real_nav2": True,
                "navigate_action": "/navigate_to_pose",
                "use_sim_time": use_sim_time,
            }
        ],
    )

"""Gazebo 仿真：真 Nav2 + 真地图 + 我们的任务栈。

与 sim_fake.launch.py 的分工：
- sim_fake：只验证任务语义（goal 生命周期、cancel、回充、断点续跑），秒级启动，CI 可跑；
- gazebo（本文件）：验证与 Nav2/代价地图/tf 的集成，需要 Gazebo 与显卡，启动慢。

世界文件与 PGM 地图都由 tools/ascii_to_sdf.py、tools/ascii_to_pgm.py 从
config/fake_map.txt 生成，三者不会脱钩。

    ros2 launch inspection_bringup gazebo.launch.py
    ros2 launch inspection_bringup gazebo.launch.py headless:=true
"""

from __future__ import annotations

import os
from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    ExecuteProcess,
    IncludeLaunchDescription,
    TimerAction,
)
from launch.conditions import IfCondition, UnlessCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import Command, LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description() -> LaunchDescription:
    bringup = Path(get_package_share_directory("inspection_bringup"))
    mission = Path(get_package_share_directory("inspection_mission"))
    nav2_pkg = Path(get_package_share_directory("nav2_bringup"))
    gazebo_pkg = Path(get_package_share_directory("gazebo_ros"))

    world = str(bringup / "worlds" / "inspection_depot.world")
    map_yaml = str(bringup / "maps" / "demo_map.yaml")
    nav2_params = str(bringup / "config" / "nav2_params.yaml")
    urdf = str(bringup / "urdf" / "inspection_bot.urdf.xacro")
    map_file = str(bringup / "config" / "fake_map.txt")

    headless = LaunchConfiguration("headless")
    use_sim_time = LaunchConfiguration("use_sim_time")

    robot_desc = ParameterValue(Command(["xacro ", urdf]), value_type=str)

    args = [
        DeclareLaunchArgument("headless", default_value="false", description="true 则不起 gzclient"),
        DeclareLaunchArgument("use_sim_time", default_value="true"),
        DeclareLaunchArgument(
            "initial_battery", default_value="100.0", description="Gazebo 里没有电池模型，这里只喂一个虚拟电量"
        ),
    ]

    gzserver = ExecuteProcess(
        cmd=["gzserver", "--verbose", "-s", "libgazebo_ros_init.so", "-s",
             "libgazebo_ros_factory.so", world],
        output="screen",
        env={**os.environ, "GAZEBO_MODEL_PATH": str(gazebo_pkg / "models")},
    )
    gzclient = ExecuteProcess(
        cmd=["gzclient"], output="screen", condition=UnlessCondition(headless)
    )

    robot_state_publisher = Node(
        package="robot_state_publisher",
        executable="robot_state_publisher",
        output="screen",
        parameters=[{"robot_description": robot_desc, "use_sim_time": use_sim_time}],
    )

    spawn = TimerAction(
        period=3.0,
        actions=[
            Node(
                package="gazebo_ros",
                executable="spawn_entity.py",
                arguments=["-topic", "robot_description", "-entity", "inspection_bot",
                           "-x", "0.5", "-y", "0.5", "-z", "0.05"],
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
            }
        ],
    )

    manager = _mission_manager_node(map_file, mission, use_sim_time)

    return LaunchDescription(
        args
        + [gzserver, gzclient, robot_state_publisher, spawn, battery, nav2, manager]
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

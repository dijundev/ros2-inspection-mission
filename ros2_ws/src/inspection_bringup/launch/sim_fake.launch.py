"""假 Nav2 仿真：不需要 Gazebo、不需要显卡，一条命令把整条链路跑起来。

用途不是"演示"，是**回归**：验证 goal 被接受、feedback 有进展、cancel 能收敛、
低电量能打断并回充、断点续跑能接上。这些都不是视觉问题，却是真车最常出事的地方。

    ros2 launch inspection_bringup sim_fake.launch.py demo:=true
"""

from __future__ import annotations

import json
from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, ExecuteProcess, TimerAction
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description() -> LaunchDescription:
    bringup_share = Path(get_package_share_directory("inspection_bringup"))
    mission_share = Path(get_package_share_directory("inspection_mission"))

    default_map = str(bringup_share / "config" / "fake_map.txt")
    default_points = str(mission_share / "config" / "points.json")
    default_plan = str(bringup_share / "missions" / "demo_plan.json")

    map_file = LaunchConfiguration("map_file")
    points_file = LaunchConfiguration("points_file")
    mission_plan = LaunchConfiguration("mission_plan")
    journal_root = LaunchConfiguration("journal_root")
    initial_battery = LaunchConfiguration("initial_battery")
    demo = LaunchConfiguration("demo")

    args = [
        DeclareLaunchArgument("map_file", default_value=default_map),
        DeclareLaunchArgument("points_file", default_value=default_points),
        DeclareLaunchArgument("mission_plan", default_value=default_plan),
        DeclareLaunchArgument("journal_root", default_value=str(Path.home() / ".ros" / "inspection_runs")),
        DeclareLaunchArgument("initial_battery", default_value="60.0"),
        DeclareLaunchArgument("demo", default_value="false", description="起完节点后自动发一次 RunMission goal"),
    ]

    fake_nav = Node(
        package="inspection_mission",
        executable="fake_nav_server",
        name="fake_nav_server",
        output="screen",
        parameters=[{"map_file": map_file, "resolution": 0.5, "speed": 0.6}],
    )

    battery = Node(
        package="inspection_mission",
        executable="battery_monitor",
        name="battery_monitor",
        output="screen",
        parameters=[
            {
                "initial_percent": initial_battery,
                "drain_per_meter": 1.2,   # 特意调大：让低电量打断在 demo 里真的会发生
                "publish_hz": 5.0,
            }
        ],
    )

    manager = Node(
        package="inspection_mission",
        executable="mission_manager",
        name="mission_manager",
        output="screen",
        parameters=[
            {
                "points_file": points_file,
                "map_file": map_file,
                "journal_root": journal_root,
                "battery_topic": "/battery/state",
                "require_real_nav2": True,   # 假 Nav2 也走同一个 NavigateToPose 接口
                "low_battery_percent": 25.0,
                "resume_battery_percent": 80.0,
            }
        ],
    )

    # 一键 demo：把计划文件读出来塞进 goal，省掉手敲一长串 JSON 的转义地狱
    plan_text = json.dumps(json.loads(Path(default_plan).read_text(encoding="utf-8")), ensure_ascii=False)
    fire_goal = TimerAction(
        period=3.0,
        actions=[
            ExecuteProcess(
                cmd=[
                    "ros2", "action", "send_goal", "/run_mission",
                    "inspection_interfaces/action/RunMission",
                    "{plan_json: '" + plan_text.replace("'", "''") + "', resume: false}",
                ],
                output="screen",
            )
        ],
        condition=IfCondition(demo),
    )

    return LaunchDescription(args + [fake_nav, battery, manager, fire_goal])

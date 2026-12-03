#!/usr/bin/env python3
"""从 ASCII 栅格图生成 Gazebo 世界文件。

为什么不让世界文件手写：手写就会和地图脱钩——改一处忘一处，仿真里"看着能过"
但地图里是墙。生成的好处是**墙和地图必然一致**，改 ASCII 后重跑一次即可。

生成物仍然提交进仓库（别人 clone 就能跑），但禁止手改。

    python tools/ascii_to_sdf.py ros2_ws/src/inspection_bringup/config/fake_map.txt \
        --out ros2_ws/src/inspection_bringup/worlds/inspection_depot.world --resolution 0.5
"""

from __future__ import annotations

import argparse
from pathlib import Path

HEADER = """<?xml version="1.0"?>
<!-- 由 tools/ascii_to_sdf.py 从 config/fake_map.txt 生成，请勿手改。 -->
<sdf version="1.9">
  <world name="inspection_depot">
    <!-- gz-sim（Gazebo Harmonic）的系统插件：不写这几个，世界里没有物理、
         没有渲染、也没有传感器更新，加载出来是一片静止的灰。 -->
    <plugin filename="gz-sim-physics-system" name="gz::sim::systems::Physics"/>
    <plugin filename="gz-sim-user-commands-system" name="gz::sim::systems::UserCommands"/>
    <plugin filename="gz-sim-scene-broadcaster-system" name="gz::sim::systems::SceneBroadcaster"/>
    <plugin filename="gz-sim-imu-system" name="gz::sim::systems::Imu"/>
    <plugin filename="gz-sim-sensors-system" name="gz::sim::systems::Sensors">
      <render_engine>ogre2</render_engine>
    </plugin>

    <!-- 光照：默认没有 sun 时 gz sim 场景是黑的，相机也拍不出东西 -->
    <light type="directional" name="sun">
      <cast_shadows>true</cast_shadows>
      <pose>0 0 10 0 0 0</pose>
      <diffuse>0.9 0.9 0.9 1</diffuse>
      <specular>0.3 0.3 0.3 1</specular>
      <direction>-0.4 0.3 -0.9</direction>
    </light>

    <physics name="1ms" type="ignored">
      <max_step_size>0.002</max_step_size>
      <real_time_factor>1.0</real_time_factor>
    </physics>

    <model name="ground_plane">
      <static>true</static>
      <link name="link">
        <collision name="collision">
          <geometry><plane><normal>0 0 1</normal><size>40 40</size></plane></geometry>
        </collision>
        <visual name="visual">
          <geometry><plane><normal>0 0 1</normal><size>40 40</size></plane></geometry>
          <material><ambient>0.35 0.36 0.38 1</ambient><diffuse>0.45 0.46 0.48 1</diffuse></material>
        </visual>
      </link>
    </model>
"""

FOOTER = """  </world>
</sdf>
"""

WALL_H = 1.2
WALL_T = 0.1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("map_ascii", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--resolution", type=float, default=0.5)
    ap.add_argument("--wall-height", type=float, default=WALL_H)
    ap.add_argument("--wall-thickness", type=float, default=WALL_T)
    args = ap.parse_args(argv)

    rows = [ln.rstrip("\n") for ln in args.map_ascii.read_text(encoding="utf-8").splitlines()]
    rows = [r for r in rows if r.strip()]
    height = len(rows)
    res = args.resolution

    parts: list[str] = []
    idx = 0
    for y, row in enumerate(rows):
        x = 0
        while x < len(row):
            if row[x] != "#":
                x += 1
                continue
            start = x
            while x < len(row) and row[x] == "#":
                x += 1
            length = (x - start) * res
            cx = (start + (x - start) / 2.0) * res
            # ASCII 首行对应世界 y 最大处，与 ascii_to_pgm 的翻转保持一致
            cy = (height - 1 - y + 0.5) * res
            parts.append(
                f"""    <model name="wall_{idx}">
      <static>true</static>
      <pose>{cx:.3f} {cy:.3f} {args.wall_height / 2:.3f} 0 0 0</pose>
      <link name="link">
        <collision name="collision">
          <geometry><box><size>{length:.3f} {args.wall_thickness:.3f} {args.wall_height:.3f}</size></box></geometry>
        </collision>
        <visual name="visual">
          <geometry><box><size>{length:.3f} {args.wall_thickness:.3f} {args.wall_height:.3f}</size></box></geometry>
          <material><ambient>0.55 0.56 0.58 1</ambient><diffuse>0.62 0.63 0.65 1</diffuse></material>
        </visual>
      </link>
    </model>"""
            )
            idx += 1

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(HEADER + "\n".join(parts) + "\n" + FOOTER, encoding="utf-8")
    print(f"{args.out.name}: {idx} wall segments from {len(rows)} rows @ {res} m/cell")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

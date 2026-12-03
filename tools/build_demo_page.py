#!/usr/bin/env python3
"""把 journal + 地图 + 点位表打成一个自包含的静态回放页（docs/demo/index.html）。

为什么不用 web/ 那套 FastAPI：GitHub Pages 只能托管静态文件，没有后端可跑。
所以这里把数据直接内联进 HTML，双击本地文件也能看，面试官点链接也能看。

    python tools/build_demo_page.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BRINGUP = REPO / "ros2_ws" / "src" / "inspection_bringup"
POINTS = REPO / "ros2_ws" / "src" / "inspection_mission" / "config" / "points.json"
JOURNAL = REPO / "examples" / "sample_journal" / "demo-nightly" / "journal.jsonl"
TEMPLATE = REPO / "docs" / "demo" / "index.template.html"
OUTPUT = REPO / "docs" / "demo" / "index.html"


def load() -> dict:
    map_rows = (BRINGUP / "config" / "fake_map.txt").read_text(encoding="utf-8").splitlines()
    map_rows = [r for r in map_rows if r.strip()]
    widths = {len(r) for r in map_rows}
    if len(widths) != 1:
        raise SystemExit(f"地图各行宽度不一致: {sorted(widths)}")

    raw_points = json.loads(POINTS.read_text(encoding="utf-8"))
    points = {
        pid: {"x": float(p["x"]), "y": float(p["y"])}
        for pid, p in raw_points["points"].items()
    }

    events = [
        json.loads(line)
        for line in JOURNAL.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    checkpoint = next((e for e in events if e["event"] == "checkpoint"), {})
    started = next(e for e in events if e["event"] == "mission_started")

    return {
        "map": map_rows,
        "resolution": float(raw_points.get("resolution", 0.5)),
        "fingerprint": started["map_fingerprint"],
        "mission_id": started["mission_id"],
        "points": points,
        "events": events,
        "trace": checkpoint.get("trace", []),
    }


def main() -> int:
    data = load()
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    # </script> 出现在 JSON 里会提前闭合 script 标签
    payload = payload.replace("</", "<\\/")

    html = TEMPLATE.read_text(encoding="utf-8")
    if "__DATA__" not in html:
        raise SystemExit("模板里没有 __DATA__ 占位符")
    OUTPUT.write_text(html.replace("__DATA__", payload), encoding="utf-8")

    print(f"map      : {len(data['map'])}x{len(data['map'][0])}")
    print(f"points   : {len(data['points'])}")
    print(f"events   : {len(data['events'])}")
    print(f"trace    : {len(data['trace'])} 步")
    print(f"output   : {OUTPUT}  ({OUTPUT.stat().st_size} B)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

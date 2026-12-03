"""任务过程可视化：把 journal JSONL 变成可以拖时间轴的回放页面。

为什么用它而不是 rosbag：巡检的事实源不是话题数据，而是**每一步的决策记录**——
哪一步开始、哪一步失败、为什么触发回充、断点续跑从第几步接上。这些都在
journal 里，而且是纯文本，事故复盘时可以直接 grep。

启动（不需要 ROS 环境，只读文件）：

    uvicorn web.app:app --port 8080
    # 浏览器打开 http://127.0.0.1:8080
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterator

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse

app = FastAPI(title="巡检任务回放", version="0.1.0")

JOURNAL_ROOT = Path(
    os.environ.get("INSPECTION_JOURNAL_ROOT", str(Path.home() / ".ros" / "inspection_runs"))
)
STATIC = Path(__file__).resolve().parent / "static"


def _missions() -> list[dict[str, Any]]:
    """列出所有跑过的任务，最近修改的排前面。"""
    if not JOURNAL_ROOT.exists():
        return []
    out = []
    for d in JOURNAL_ROOT.iterdir():
        j = d / "journal.jsonl"
        if not j.is_file():
            continue
        st = j.stat()
        out.append(
            {
                "mission_id": d.name,
                "path": str(j),
                "mtime": st.st_mtime,
                "bytes": st.st_size,
                "lines": _count_lines(j),
            }
        )
    return sorted(out, key=lambda m: m["mtime"], reverse=True)


def _count_lines(path: Path) -> int:
    with path.open("rb") as fh:
        return sum(1 for _ in fh)


def _events(path: Path) -> Iterator[dict[str, Any]]:
    """逐行解析。半行（进程被杀时留下的）直接跳过，不整个文件作废。"""
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                yield {"seq": -1, "event": "corrupt_line", "lineno": lineno, "raw": line[:200]}
                continue
            yield ev


def _journal_for(mission_id: str) -> Path:
    # mission_id 直接拼路径会有目录穿越风险，这里只允许一级、且必须真实存在
    if "/" in mission_id or "\\" in mission_id or mission_id in {"", ".", ".."}:
        raise HTTPException(status_code=400, detail="bad mission_id")
    path = JOURNAL_ROOT / mission_id / "journal.jsonl"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="mission not found")
    return path


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse((STATIC / "index.html").read_text(encoding="utf-8"))


@app.get("/api/missions")
def missions() -> JSONResponse:
    return JSONResponse({"mission_root": str(JOURNAL_ROOT), "missions": _missions()})


@app.get("/api/missions/{mission_id}")
def mission_detail(mission_id: str) -> JSONResponse:
    path = _journal_for(mission_id)
    events = list(_events(path))
    return JSONResponse(
        {
            "mission_id": mission_id,
            "events": events,
            "summary": _summary(events),
        }
    )


def _summary(events: list[dict[str, Any]]) -> dict[str, Any]:
    """从事件流里还原结论：完成了几步、被打断几次、最终状态。"""
    completed = 0
    charge_events = 0
    final_state = "UNKNOWN"
    for ev in events:
        name = ev.get("event")
        if name == "step_succeeded":
            completed += 1
        elif name == "charge_triggered":
            charge_events += 1
        elif name == "mission_finished":
            final_state = str(ev.get("state", "UNKNOWN"))
    return {
        "completed_steps": completed,
        "charge_events": charge_events,
        "final_state": final_state,
        "event_count": len(events),
    }


@app.websocket("/ws/{mission_id}")
async def stream(websocket: WebSocket, mission_id: str) -> None:
    """边跑边看：先补发历史，然后按文件增长持续推送新行。"""
    await websocket.accept()
    try:
        path = _journal_for(mission_id)
    except HTTPException as exc:
        await websocket.send_json({"event": "error", "detail": exc.detail})
        await websocket.close()
        return

    sent = 0
    try:
        while True:
            events = list(_events(path))
            for ev in events[sent:]:
                await websocket.send_json(ev)
            sent = len(events)
            import asyncio

            await asyncio.sleep(0.4)
    except WebSocketDisconnect:
        return

"""执行日志（JSONL）与断点续跑。

规则：**每一步落盘，落盘之后才算完成。**

不是「任务结束写一条总结」，而是每步 dispatcher 完成就 append 一行并 flush。
理由很实际：断电/急停/进程被 kill 的时候，内存里的进度全没了，而机器人已经动过
的地方是真的动过了。恢复时必须知道「到底哪一步是真的做完了」。

文件：``runs/<mission_id>/journal.jsonl``，每行一个事件，最后一行可能被截断（写一半
断电），load() 会容忍并丢弃它。
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator


@dataclass
class JournalRecord:
    seq: int
    t: float
    event: str
    data: dict[str, Any]

    @property
    def step_index(self) -> int | None:
        v = self.data.get("step_index")
        return int(v) if isinstance(v, int) else None


class Journal:
    def __init__(self, root: str | Path, mission_id: str):
        if not mission_id:
            raise ValueError("mission_id is required")
        self.mission_id = mission_id
        self.dir = Path(root) / mission_id
        self.path = self.dir / "journal.jsonl"
        self._seq = 0
        self._fh = None

    # ---------------- 写 ----------------

    def _ensure_open(self) -> None:
        if self._fh is not None:
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        self._fh = open(self.path, "a", encoding="utf-8")
        # 接着已有文件的 seq 往下写，避免重启后 seq 重复
        for rec in self.load():
            self._seq = max(self._seq, rec.seq)

    def append(self, event: str, **data: Any) -> JournalRecord:
        self._ensure_open()
        self._seq += 1
        rec = {"seq": self._seq, "t": round(time.time(), 3), "event": event, **data}
        assert self._fh is not None
        self._fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
        self._fh.flush()
        os.fsync(self._fh.fileno())
        return JournalRecord(seq=self._seq, t=rec["t"], event=event, data=data)

    def checkpoint(self, **state: Any) -> None:
        self.append("checkpoint", **state)

    # ---------------- 读 ----------------

    def load(self) -> list[JournalRecord]:
        if not self.path.exists():
            return []
        out: list[JournalRecord] = []
        with open(self.path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    raw = json.loads(line)
                except json.JSONDecodeError:
                    # 掉电时最后一行可能写了一半，丢弃即可
                    continue
                if not isinstance(raw, dict) or "event" not in raw:
                    continue
                out.append(
                    JournalRecord(
                        seq=int(raw.get("seq", 0)),
                        t=float(raw.get("t", 0.0)),
                        event=str(raw["event"]),
                        data={k: v for k, v in raw.items() if k not in ("seq", "t", "event")},
                    )
                )
        return out

    def events(self, event: str) -> list[JournalRecord]:
        return [r for r in self.load() if r.event == event]

    # ---------------- 断点续跑 ----------------

    def completed_steps(self) -> set[int]:
        """哪些 step 是真的做完了。canceled/aborted 的步骤不算完成。"""
        done: set[int] = set()
        for r in self.load():
            idx = r.step_index
            if idx is None:
                continue
            if r.event == "step_succeeded":
                done.add(idx)
            elif r.event in ("step_failed", "step_skipped"):
                done.discard(idx)
        return done

    def resume_index(self, total_steps: int) -> int:
        """返回应从第几步继续。已完成的是前缀之外的部分（跳点）会被跳过。"""
        done = self.completed_steps()
        if not done:
            return 0
        idx = 0
        while idx < total_steps and idx in done:
            idx += 1
        return idx

    def pending_steps(self, total_steps: int) -> list[int]:
        done = self.completed_steps()
        return [i for i in range(total_steps) if i not in done]

    def last_checkpoint(self) -> dict[str, Any] | None:
        cps = self.events("checkpoint")
        return cps[-1].data if cps else None

    def summary(self) -> dict[str, Any]:
        recs = self.load()
        counts: dict[str, int] = {}
        for r in recs:
            counts[r.event] = counts.get(r.event, 0) + 1
        return {
            "mission_id": self.mission_id,
            "records": len(recs),
            "events": counts,
            "completed_steps": sorted(self.completed_steps()),
        }

    def iter_lines(self) -> Iterator[str]:
        """原始行，供日志搬运/取证使用；不含容错。"""
        if not self.path.exists():
            return
        with open(self.path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.rstrip("\n")
                if line:
                    yield line

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None

    def __enter__(self) -> "Journal":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

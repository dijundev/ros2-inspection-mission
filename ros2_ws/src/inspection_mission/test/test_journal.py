"""JSONL 执行日志与断点续跑。"""

import json

import pytest

from inspection_mission.journal import Journal


def test_append_and_load(tmp_path):
    j = Journal(tmp_path, "M-1")
    j.append("mission_started", total=3)
    j.append("step_succeeded", step_index=0)
    j.append("step_succeeded", step_index=1)
    recs = j.load()
    assert [r.event for r in recs] == ["mission_started", "step_succeeded", "step_succeeded"]
    assert [r.seq for r in recs] == [1, 2, 3]
    assert recs[1].step_index == 0


def test_empty_mission_id_rejected(tmp_path):
    with pytest.raises(ValueError):
        Journal(tmp_path, "")


def test_load_on_missing_file_is_empty(tmp_path):
    assert Journal(tmp_path, "M-none").load() == []


def test_truncated_last_line_is_ignored(tmp_path):
    j = Journal(tmp_path, "M-1")
    j.append("step_succeeded", step_index=0)
    j.close()
    with open(j.path, "a", encoding="utf-8") as fh:
        fh.write('{"seq": 2, "event": "step_succ')   # 模拟写一半掉电
    recs = j.load()
    assert len(recs) == 1
    assert recs[0].event == "step_succeeded"


def test_garbage_lines_skipped(tmp_path):
    j = Journal(tmp_path, "M-1")
    j.dir.mkdir(parents=True, exist_ok=True)
    with open(j.path, "w", encoding="utf-8") as fh:
        fh.write("not json\n")
        fh.write(json.dumps({"seq": 5, "t": 1.0, "event": "step_succeeded", "step_index": 2}) + "\n")
    recs = j.load()
    assert len(recs) == 1
    assert recs[0].seq == 5


def test_seq_continues_after_reopen(tmp_path):
    j = Journal(tmp_path, "M-1")
    j.append("a")
    j.close()
    j2 = Journal(tmp_path, "M-1")
    rec = j2.append("b")
    assert rec.seq == 2


def test_completed_steps_only_counts_success(tmp_path):
    j = Journal(tmp_path, "M-1")
    j.append("step_succeeded", step_index=0)
    j.append("step_succeeded", step_index=1)
    j.append("step_failed", step_index=1)
    j.append("step_skipped", step_index=2)
    assert j.completed_steps() == {0}


def test_resume_index_walks_completed_prefix(tmp_path):
    j = Journal(tmp_path, "M-1")
    for i in (0, 1, 2):
        j.append("step_succeeded", step_index=i)
    assert j.resume_index(5) == 3
    assert j.pending_steps(5) == [3, 4]


def test_resume_index_stops_at_hole(tmp_path):
    j = Journal(tmp_path, "M-1")
    j.append("step_succeeded", step_index=0)
    j.append("step_succeeded", step_index=2)
    # 1 没做完，必须从 1 重来，不能「跳过空洞」
    assert j.resume_index(4) == 1


def test_resume_index_all_done(tmp_path):
    j = Journal(tmp_path, "M-1")
    for i in range(3):
        j.append("step_succeeded", step_index=i)
    assert j.resume_index(3) == 3
    assert j.pending_steps(3) == []


def test_checkpoint_and_summary(tmp_path):
    j = Journal(tmp_path, "M-1")
    j.append("step_succeeded", step_index=0)
    j.checkpoint(state="RUNNING", completed=1)
    cp = j.last_checkpoint()
    assert cp["state"] == "RUNNING"
    s = j.summary()
    assert s["mission_id"] == "M-1"
    assert s["events"]["step_succeeded"] == 1
    assert s["completed_steps"] == [0]


def test_separate_missions_are_isolated(tmp_path):
    a = Journal(tmp_path, "M-A")
    b = Journal(tmp_path, "M-B")
    a.append("step_succeeded", step_index=0)
    assert b.completed_steps() == set()
    assert a.path != b.path


def test_iter_lines_returns_raw(tmp_path):
    j = Journal(tmp_path, "M-1")
    j.append("x", v=1)
    j.close()
    lines = list(j.iter_lines())
    assert len(lines) == 1
    assert json.loads(lines[0])["event"] == "x"

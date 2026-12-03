#!/usr/bin/env python3
"""把工作区目录推到 GitHub（本机没有 git.exe，只能走 Git Data API）。

步骤：blobs → 一个 tree（含全部文件）→ commit → 移动 refs/heads/main。
一次调用只产生一个 commit，不像逐文件 Contents API 那样留一串中间提交。

用法：
    python push_repo.py <repo_dir> <owner/repo> <token> [--message MSG] [--check]
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

SKIP_DIRS = {
    ".git", "__pycache__", ".pytest_cache", ".ci_runs", "build", "install", "log",
    ".venv", "venv", "node_modules", ".mypy_cache", ".ruff_cache", "runs",
}
SKIP_SUFFIX = {".pyc", ".pyo", ".swp", ".orig", ".rej"}
SKIP_NAMES = {".DS_Store", "Thumbs.db"}
MAX_BLOB = 40 * 1024 * 1024

API = "https://api.github.com"


def call(method: str, path: str, token: str, payload=None):
    url = path if path.startswith("http") else API + path
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", "dijundev-push-script")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read().decode()
            return r.status, (json.loads(body) if body.strip() else {})
    except urllib.error.HTTPError as e:
        body = e.read().decode()
        return e.code, {"error": body[:2000]}


def collect(root: Path):
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = Path(dirpath).relative_to(root)
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            if name in SKIP_NAMES or Path(name).suffix in SKIP_SUFFIX:
                continue
            p = Path(dirpath) / name
            rel = (rel_dir / name).as_posix()
            if rel.startswith("./"):
                rel = rel[2:]

            size = p.stat().st_size
            if size > MAX_BLOB:
                raise SystemExit(f"文件过大，Git Data API 单文件限制 40MB: {rel} ({size})")
            raw = p.read_bytes()
            try:
                text = raw.decode("utf-8")
                mode = "100644"
                files.append({"path": rel, "content": text, "encoding": "utf-8", "size": size})
            except UnicodeDecodeError:
                files.append({
                    "path": rel,
                    "content": base64.b64encode(raw).decode(),
                    "encoding": "base64",
                    "size": size,
                    "binary": True,
                })
    # 保留 .github / .gitignore 这类点文件（上面的 walk 只过滤了点开头目录）
    return files


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("root", type=Path)
    ap.add_argument("repo")
    ap.add_argument("token")
    ap.add_argument("--message", default="feat: 巡检任务执行栈（接口 / 校验 / 终态机 / 断点续跑 / 回充 / 回放）")
    ap.add_argument("--branch", default="main")
    ap.add_argument("--check", action="store_true", help="只列文件，不推送")
    args = ap.parse_args()

    files = collect(args.root)
    total = sum(f["size"] for f in files)
    print(f"待推送: {len(files)} 个文件, {total/1024:.1f} KiB")
    for f in files:
        print(f"  {'B' if f.get('binary') else 'T'} {f['size']:>7d}  {f['path']}")
    if args.check:
        return 0

    code, info = call("GET", f"/repos/{args.repo}", args.token)
    if code != 200:
        print(f"仓库不可读 [{code}]: {info}", file=sys.stderr)
        return 1
    default = info["default_branch"]

    code, ref = call("GET", f"/repos/{args.repo}/git/ref/heads/{args.branch}", args.token)
    if code != 200:
        # 空仓库的坑：Git Data API 会返回 409 "Git Repository is empty."，
        # 必须先用 Contents API 落一个初始提交，把 git 对象库建出来。
        print("分支不存在，先用 Contents API 初始化仓库")
        seed = next((f for f in files if f["path"] == "README.md"), None)
        if seed is None:
            print("没有 README.md 可用作初始提交", file=sys.stderr)
            return 1
        code, out = call(
            "PUT", f"/repos/{args.repo}/contents/README.md", args.token,
            {"message": "docs: 初始化仓库", "branch": args.branch,
             "content": base64.b64encode(seed["content"].encode()).decode()},
        )
        if code not in (200, 201):
            print(f"初始化失败 [{code}]: {out}", file=sys.stderr)
            return 1
        print(f"初始提交: {out['commit']['sha']}")
        code, ref = call("GET", f"/repos/{args.repo}/git/ref/heads/{args.branch}", args.token)
        if code != 200:
            print(f"仍读不到分支 [{code}]: {ref}", file=sys.stderr)
            return 1

    parent = ref["object"]["sha"] if code == 200 else None
    print(f"分支 {args.branch} 当前 HEAD: {parent or '(空仓库)'}  default={default}")

    entries = []
    for i, f in enumerate(files, 1):
        payload = {"content": f["content"], "encoding": f["encoding"]}
        code, blob = call("POST", f"/repos/{args.repo}/git/blobs", args.token, payload)
        if code not in (200, 201):
            print(f"blob 失败 [{code}] {f['path']}: {blob}", file=sys.stderr)
            return 1
        entries.append({"path": f["path"], "mode": "100644", "type": "blob", "sha": blob["sha"]})
        if i % 10 == 0 or i == len(files):
            print(f"  blobs {i}/{len(files)}")

    code, tree = call("POST", f"/repos/{args.repo}/git/trees", args.token, {"tree": entries})
    if code not in (200, 201):
        print(f"tree 失败 [{code}]: {tree}", file=sys.stderr)
        return 1
    print(f"tree: {tree['sha']}")

    commit_payload = {"message": args.message, "tree": tree["sha"]}
    if parent:
        commit_payload["parents"] = [parent]
    code, commit = call("POST", f"/repos/{args.repo}/git/commits", args.token, commit_payload)
    if code not in (200, 201):
        print(f"commit 失败 [{code}]: {commit}", file=sys.stderr)
        return 1
    print(f"commit: {commit['sha']}")

    if parent:
        code, out = call(
            "PATCH", f"/repos/{args.repo}/git/refs/heads/{args.branch}", args.token,
            {"sha": commit["sha"], "force": False},
        )
    else:
        code, out = call(
            "POST", f"/repos/{args.repo}/git/refs", args.token,
            {"ref": f"refs/heads/{args.branch}", "sha": commit["sha"]},
        )
    if code not in (200, 201):
        print(f"更新 ref 失败 [{code}]: {out}", file=sys.stderr)
        return 1
    print(f"refs/heads/{args.branch} → {out['object']['sha']}")
    print(f"https://github.com/{args.repo}/commit/{commit['sha']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

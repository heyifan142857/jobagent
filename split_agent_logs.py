#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
split_agent_logs.py

按 task_id 拆分 agent-execution.jsonl，每个任务生成一个独立 JSON 文件。
同时输出任务聚合摘要（兼容 execution_logger.to_task_dict() 结构）。

用法:
    python split_agent_logs.py
    python split_agent_logs.py --input agent-service/logs/agent-execution.jsonl --output agent-service/logs/tasks
    python split_agent_logs.py --summary-only
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="按 task_id 拆分 Agent 执行日志",
    )
    parser.add_argument(
        "--input", "-i",
        type=Path,
        default=Path(__file__).parent / "agent-service" / "logs" / "agent-execution.jsonl",
        help="输入的 JSONL 日志文件路径",
    )
    parser.add_argument(
        "--output", "-o",
        type=Path,
        default=Path(__file__).parent / "agent-service" / "logs" / "tasks",
        help="输出目录（每个 task 一个子目录）",
    )
    parser.add_argument(
        "--summary-only",
        action="store_true",
        help="仅打印汇总统计，不写文件",
    )
    parser.add_argument(
        "--pretty",
        action="store_true",
        default=True,
        help="格式化输出 JSON（默认开启）",
    )
    return parser.parse_args()


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """读取 JSONL，跳过损坏的行并报告。"""
    entries: list[dict[str, Any]] = []
    if not path.exists():
        print(f"[错误] 日志文件不存在: {path}", file=sys.stderr)
        sys.exit(1)

    with path.open("r", encoding="utf-8") as f:
        for line_no, raw in enumerate(f, 1):
            raw = raw.strip()
            if not raw:
                continue
            try:
                entries.append(json.loads(raw))
            except json.JSONDecodeError as exc:
                print(
                    f"[警告] 第 {line_no} 行 JSON 解析失败（已跳过）: {exc}",
                    file=sys.stderr,
                )
    return entries


def group_by_task(entries: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    tasks: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entry in entries:
        tid = entry.get("task_id", "unknown")
        tasks[tid].append(entry)
    # 每个 task 内部按时间排序
    for tid in tasks:
        tasks[tid].sort(key=lambda e: e.get("timestamp", ""))
    return dict(tasks)


def build_task_dict(task_id: str, entries: list[dict[str, Any]]) -> dict[str, Any]:
    """模拟 AgentExecutionLogger.to_task_dict() 的聚合逻辑。"""
    task_start = next((e for e in entries if e.get("stage") == "task_start"), None)
    plan = next((e for e in entries if e.get("stage") == "plan"), None)
    task_end = next((e for e in entries if e.get("stage") == "task_end"), None)

    # 统计工具调用
    tool_calls = [
        e for e in entries
        if e.get("stage") == "tool_call"
    ]
    tool_results = [
        e for e in entries
        if e.get("stage") == "tool_result"
    ]
    successes = sum(
        1 for e in tool_results
        if e.get("data", {}).get("success") is True
    )
    failures = sum(
        1 for e in tool_results
        if e.get("data", {}).get("success") is False
    )
    plan_adjustments = [
        e for e in entries
        if e.get("stage") == "plan_adjustment"
    ]

    # 计算耗时（秒）
    duration_sec: float | None = None
    if entries:
        try:
            t0 = datetime.fromisoformat(entries[0].get("timestamp", ""))
            t1 = datetime.fromisoformat(entries[-1].get("timestamp", ""))
            duration_sec = (t1 - t0).total_seconds()
        except Exception:
            pass

    return {
        "task_id": task_id,
        "user_message": (
            task_start.get("data", {}).get("message", "")
            if task_start else ""
        ),
        "context_summary": (
            task_start.get("data", {}).get("context_summary", "")
            if task_start else ""
        ),
        "plan": (
            plan.get("data", {}).get("steps", [])
            if plan else []
        ),
        "total_steps": (
            task_end.get("data", {}).get("total_steps", 0)
            if task_end else 0
        ),
        "response_preview": (
            task_end.get("data", {}).get("response_preview", "")
            if task_end else ""
        ),
        "statistics": {
            "tool_calls_count": len(tool_calls),
            "tool_success_count": successes,
            "tool_failure_count": failures,
            "plan_adjustment_count": len(plan_adjustments),
            "duration_seconds": duration_sec,
        },
        "plan_adjustments": [
            {
                "timestamp": e.get("timestamp"),
                "reason": e.get("data", {}).get("reason", ""),
                "old_plan": e.get("data", {}).get("old_plan", []),
                "new_plan": e.get("data", {}).get("new_plan", []),
            }
            for e in plan_adjustments
        ],
        "execution": [
            {
                "stage": e.get("stage"),
                "timestamp": e.get("timestamp"),
                "data": e.get("data"),
            }
            for e in entries
        ],
    }


def write_task_file(
    output_dir: Path,
    task_id: str,
    task_dict: dict[str, Any],
    *,
    pretty: bool = True,
) -> Path:
    """写入单个任务的聚合 JSON 文件。"""
    task_dir = output_dir / task_id
    task_dir.mkdir(parents=True, exist_ok=True)

    file_path = task_dir / "task.json"
    indent = 2 if pretty else None
    with file_path.open("w", encoding="utf-8") as f:
        json.dump(task_dict, f, ensure_ascii=False, indent=indent, default=str)
    return file_path


def print_summary(task_id: str, task_dict: dict[str, Any]) -> None:
    stats = task_dict.get("statistics", {})
    print(f"\n{'='*60}")
    print(f"Task ID : {task_id}")
    print(f"Message : {task_dict.get('user_message', '')[:60]}...")
    print(f"Plan    : {task_dict.get('plan', [])}")
    print(f"Steps   : {task_dict.get('total_steps', 0)}")
    print(f"Tools   : {stats.get('tool_calls_count', 0)} called, "
          f"{stats.get('tool_success_count', 0)} success, "
          f"{stats.get('tool_failure_count', 0)} failure")
    print(f"Adjusts : {stats.get('plan_adjustment_count', 0)}")
    print(f"Duration: {stats.get('duration_seconds', 'N/A')}s")
    adj = task_dict.get("plan_adjustments", [])
    if adj:
        for a in adj:
            print(f"  - [{a.get('timestamp', '')}] {a.get('reason', '')}")


def main() -> None:
    args = parse_args()

    print(f"[INFO] 读取日志: {args.input}")
    entries = read_jsonl(args.input)
    print(f"[INFO] 共读取 {len(entries)} 条日志记录")

    tasks = group_by_task(entries)
    print(f"[INFO] 共识别 {len(tasks)} 个独立任务")

    if not args.summary_only:
        print(f"[INFO] 输出目录: {args.output}")

    for task_id, task_entries in tasks.items():
        task_dict = build_task_dict(task_id, task_entries)
        print_summary(task_id, task_dict)

        if not args.summary_only:
            out_path = write_task_file(
                args.output, task_id, task_dict, pretty=args.pretty
            )
            print(f"[INFO] 已写入: {out_path}")

    if not args.summary_only:
        print(f"\n[完成] 所有任务文件已生成到: {args.output}")


if __name__ == "__main__":
    main()

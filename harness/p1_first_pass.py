"""只读 F16 报告。运行 python -m harness.p1_first_pass records/<run_id>。"""

import argparse
import json
from collections import Counter, defaultdict
from collections.abc import Mapping
from pathlib import Path
from typing import Any

CHANNELS = ("sdk_extract", "sdk_agent", "direct_http")


def resolve_channel(call: Mapping[str, Any]) -> str:
    explicit = call.get("channel")
    if isinstance(explicit, str) and explicit:
        return explicit
    stage = str(call.get("stage") or "")
    if stage == "extract":
        return "sdk_extract"
    if stage == "agent":
        return "sdk_agent"
    if stage in {"drawing", "report"} or stage.startswith("seal_"):
        return "direct_http"
    return ""


def summarize(calls):
    counts = Counter(c["first_pass"] for c in calls)
    if counts.keys() - {"D", "W", "L", "I", "unknown", "transport"}:
        raise ValueError("无法识别的首答状态")
    d, w, local, invalid = (counts[k] for k in "DWLI")
    n = d + w + local + invalid

    def rate(hits):
        return f"{hits}/{n} ({hits / n:.1%})" if n else "N/A"

    terminal = Counter(c["terminal"] for c in calls)
    retries = sum(c["retries"] for c in calls)
    rejected = sum(c["sdk_rejected"] for c in calls)
    reasons = Counter(
        reason
        for c in calls
        for reason in (c.get("first_pass_reasons") or ())
    )
    reason_text = f" 细因 {dict(sorted(reasons.items()))}" if reasons else ""
    return (
        f"首次合法 {rate(d)} 免重开 {rate(d + w + local)} "
        f"D/W/L/I {d}/{w}/{local}/{invalid} 未知 {counts['unknown']} 传输故障 {counts['transport']} "
        f"应用重试 {retries} SDK拒收任务 {rejected} 终态 {dict(sorted(terminal.items()))}"
        f"{reason_text}"
    )


def report(directory: Path):
    meta = json.loads((directory / "_run.json").read_text(encoding="utf-8"))
    groups = defaultdict(list)
    tracks = defaultdict(list)
    by_channel = defaultdict(list)
    print(f"{meta['run_id']} · E2 单次运行，仅限本轮已采集的提取任务")
    for path in sorted(directory.glob("case-*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        label = record["case"]["label"]
        if not record["tracks"]:
            print(label, "未采集")
        for track in record["tracks"]:
            name = track["track"]
            if "probe_calls" not in track:
                print(label, name, "未采集")
                continue
            calls = track["probe_calls"]
            tracks[name].extend(calls)
            if not calls:
                print(label, name, "无提取任务", summarize(calls))
            for call in calls:
                channel = resolve_channel(call)
                by_channel[(name, channel or "unclassified")].append(call)
                key = (
                    name,
                    label,
                    call["probe"],
                    call["stage"],
                    call["page_no"] or 0,
                    call["rule_id"],
                )
                groups[key].append(call)
    for key, calls in sorted(groups.items()):
        track, label, probe, stage, page, rule = key
        channel = resolve_channel(calls[0]) or "-"
        print(track, label, probe, stage, f"页{page or '-'}", rule, f"[{channel}]", summarize(calls))
    for (track, channel), calls in sorted(by_channel.items()):
        print("通道", track, channel, summarize(calls))
    for track, calls in sorted(tracks.items()):
        print("合计", track, summarize(calls))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    report(parser.parse_args().directory)

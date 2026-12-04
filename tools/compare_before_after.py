#!/usr/bin/env python3
"""对比修复前后的网表，判定改善 / 无改善 / 引入新问题。

## 为什么必须有这一步

只报「修复后 0 错误」是不够的。上一轮我就踩到了：把 24V 改成 12V 后，
两个错误确实消失了，**但 3V3 整条网络也一起消失了**——因为我的修改算法
误删了相邻的导线。如果只看"错误数归零"，会把它当成一次成功。

所以判定必须是三元的：

* ``改善``     —— 错误减少，且原有连接一个不少
* ``无改善``   —— 错误没减少
* ``引入新问题`` —— 错误变多，或有连接丢失

这是项目里"Agent 必须自证"那句话的技术落点。检测器做不到，
因为它没有"修改"这个动作，也就无从对比。

用法：

    python3 -I tools/compare_before_after.py <before.json> <after.json>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.extract.netlist import parse_netlist_json  # noqa: E402
from src.knowledge.library import Library  # noqa: E402
from src.rules.base import Severity  # noqa: E402
from src.rules.voltage_domain import check_absolute_max  # noqa: E402


def analyse(path: Path, library: Library):
    raw = json.loads(path.read_text(encoding="utf-8"))
    nl = parse_netlist_json(path.read_text(encoding="utf-8"))

    parts = {}
    for comp in (raw.get("components") or {}).values():
        props = (comp or {}).get("props") or {}
        des, part = props.get("Designator"), props.get("Supplier Part")
        if des and part:
            parts[str(des)] = str(part)

    violations = check_absolute_max(nl, library, designator_to_part=parts)

    # 连接集合：忽略网络名，只看「哪些引脚连在一起」
    groups = {}
    for net in nl.net_names:
        groups[net] = frozenset(f"{p.designator}.{p.pin_number}" for p in nl.pins_on(net))
    conns = frozenset(groups.values())

    counts = {s: sum(1 for v in violations if v.severity is s) for s in Severity}
    return nl, violations, counts, conns


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 2

    library = Library()
    library.load_dir(ROOT / "data" / "parts")

    before_path, after_path = Path(argv[1]), Path(argv[2])
    nl_b, v_b, c_b, conn_b = analyse(before_path, library)
    nl_a, v_a, c_a, conn_a = analyse(after_path, library)

    print(f"{'':10}{'修复前':>10}{'修复后':>10}{'变化':>8}")
    for sev, label in ((Severity.ERROR, "错误"), (Severity.WARNING, "警告"),
                       (Severity.UNDETERMINED, "无法判定")):
        d = c_a[sev] - c_b[sev]
        arrow = "->" if d == 0 else ("↓" if d < 0 else "↑")
        print(f"{label:10}{c_b[sev]:>10}{c_a[sev]:>10}   {arrow}{abs(d)}")
    print()

    print(f"网络: {len(nl_b.nets)} -> {len(nl_a.nets)}")
    print(f"连接引脚: {sum(len(v) for v in nl_b.nets.values())} -> "
          f"{sum(len(v) for v in nl_a.nets.values())}")

    lost = conn_b - conn_a
    gained = conn_a - conn_b
    if lost:
        print(f"\n丢失的连接（{len(lost)} 组）:")
        for g in lost:
            print(f"  ✗ {sorted(g)}")
    if gained:
        print(f"\n新增的连接（{len(gained)} 组）:")
        for g in gained:
            print(f"  + {sorted(g)}")

    print()
    if c_a[Severity.ERROR] > c_b[Severity.ERROR] or lost:
        verdict = "引入新问题"
    elif c_a[Severity.ERROR] < c_b[Severity.ERROR]:
        verdict = "改善"
    else:
        verdict = "无改善"
    print(f"判定: {verdict}")

    return 0 if verdict == "改善" else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

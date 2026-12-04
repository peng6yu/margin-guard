#!/usr/bin/env python3
"""最小可运行闭环：真实 .eprj3 工程 -> 网表 -> 规格库 -> 规则 A -> 报告。

这是项目的第一条竖向切片：只覆盖规则 A，但每一层都是真的。

用法：

    # 先拿到网表（需要客户端在运行，且图页已被激活）
    lceda-pro open --path <工程>/<工程>.eprj3 --headless true
    lceda-pro invoke --session <id> --code-file tools/dump-netlist.js > netlist.json

    # 再跑规则
    python3 -I tools/run_rule_a.py netlist.json

退出码：0 = 无 error；1 = 有 error；2 = 输入有问题。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.extract.netlist import NetlistFormatError, parse_netlist_json  # noqa: E402
from src.knowledge.library import Library  # noqa: E402
from src.rules.base import Severity  # noqa: E402
from src.rules.voltage_domain import check_absolute_max  # noqa: E402

ICON = {
    Severity.ERROR: "✗ 错误      ",
    Severity.WARNING: "⚠ 警告      ",
    Severity.UNDETERMINED: "? 无法判定  ",
    Severity.INFO: "i 信息      ",
}


def designator_parts(raw: dict) -> dict[str, str]:
    """从网表自带的 props 抽出 位号 -> 立创编号。"""
    out: dict[str, str] = {}
    for comp in (raw.get("components") or {}).values():
        if not isinstance(comp, dict):
            continue
        props = comp.get("props") or {}
        des, part = props.get("Designator"), props.get("Supplier Part")
        if des and part:
            out[str(des)] = str(part)
    return out


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    src = Path(argv[1])
    if not src.is_file():
        print(f"输入文件不存在: {src}")
        return 2

    text = src.read_text(encoding="utf-8")
    try:
        netlist = parse_netlist_json(text)
    except NetlistFormatError as e:
        print(f"网表解析失败: {e}")
        return 2

    library = Library()
    library.load_dir(ROOT / "data" / "parts")

    part_map = designator_parts(json.loads(text))
    violations = check_absolute_max(netlist, library, designator_to_part=part_map)

    print(f"工程网表: {src}")
    print(f"网络 {len(netlist.nets)} 个 / 连接引脚 {sum(len(v) for v in netlist.nets.values())} 个"
          f" / 未连接引脚 {len(netlist.floating)} 个")
    print(f"规格库覆盖: {len(library.parts)} 颗器件")
    for d in library.diagnostics:
        print(f"  ! {d}")
    print()

    if not violations:
        print("规则 A：未发现问题。")
        return 0

    order = {Severity.ERROR: 0, Severity.WARNING: 1,
             Severity.UNDETERMINED: 2, Severity.INFO: 3}
    for v in sorted(violations, key=lambda x: (order[x.severity], x.net, x.designator)):
        print(f"{ICON[v.severity]} {v.net or '(无网络)'} / {v.designator}.{v.pin}")
        print(f"    {v.message}")
        if v.margin_pct is not None:
            print(f"    余量 {v.margin_pct:+.1f}%    实测 {v.measured} / 限值 {v.limit} {v.unit}")
        if v.source:
            s = v.source
            print(f"    出处 {s['doc']} 第 {s['page']} 页 / {s['table']}")
            print(f"         原文: {s['excerpt']}")
        if v.detail:
            print(f"    依据: {v.detail}")
        print()

    errors = sum(1 for v in violations if v.severity is Severity.ERROR)
    warnings = sum(1 for v in violations if v.severity is Severity.WARNING)
    unknown = sum(1 for v in violations if v.severity is Severity.UNDETERMINED)
    print(f"汇总: {errors} 错误 / {warnings} 警告 / {unknown} 无法判定")
    if unknown:
        print("  无法判定的条目不计入通过——补齐规格库后才能给出结论。")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

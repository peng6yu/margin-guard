#!/usr/bin/env python3
"""规格库质量报告：覆盖率、出处完整性、各规则的可用性。

用途有两个：

1. **开发时**看还缺什么数据，决定下一批补哪颗器件
2. **评审时**证明数据质量——每个数字都有出处，没有一条是编的

用法：

    python3 -I tools/library_report.py            # 全库概览
    python3 -I tools/library_report.py <netlist.json>   # 结合真实工程看覆盖率
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.extract.netlist import NetlistFormatError, parse_netlist_json  # noqa: E402
from src.knowledge.library import Library, Value  # noqa: E402


def check_source(v: Value, path: str, problems: list[str]) -> None:
    s = v.source
    if s is None:
        problems.append(f"{path}: 缺出处")
        return
    for name in ("doc", "page", "table", "excerpt"):
        if not getattr(s, name):
            problems.append(f"{path}: 出处缺少 {name}")
    if s.page < 1:
        problems.append(f"{path}: 页码非法 {s.page}")


def report_library(lib: Library) -> int:
    print("== 规格库概览 ==")
    print(f"器件数: {len(lib.parts)}")
    by_cat: dict[str, int] = {}
    for p in lib.parts.values():
        by_cat[p.category or "(未分类)"] = by_cat.get(p.category or "(未分类)", 0) + 1
    for cat, n in sorted(by_cat.items()):
        print(f"  {cat:14} {n}")
    print()

    problems: list[str] = []
    value_count = 0
    print("== 逐器件 ==")
    for pid in sorted(lib.parts):
        p = lib.parts[pid]
        n_params = len(p.parameters)
        n_pins = len(p.pins)
        n_pin_params = sum(len(v) for v in p.pins.values())
        value_count += n_params + n_pin_params

        for name, v in p.parameters.items():
            check_source(v, f"{pid}.{name}", problems)
        for pin, params in p.pins.items():
            for name, v in params.items():
                check_source(v, f"{pid}.{pin}.{name}", problems)

        rule_a = "A✓" if any("vin_abs_max" in m for m in p.pins.values()) else "A-"
        # 规则 B 跨器件：IC 侧要「退耦要求」，电容侧要「DC-Bias 曲线」，单颗器件只可能满足半边
        has_decoup_req = any(
            k in {"decoupling_min", "cout_min"}
            for m in p.pins.values() for k in m
        ) or "cout_min" in p.parameters
        has_dcbias = "dc_bias_curve" in p.parameters
        if has_decoup_req and has_dcbias:
            rule_b = "B✓"
        elif has_decoup_req:
            rule_b = "B-half"     # 有需求，缺曲线
        else:
            rule_b = "B-"
        rule_c = "C✓" if "dropout_max" in p.parameters and "vout" in p.parameters else "C-"
        print(f"  {pid:10} {p.manufacturer_part:22} [{p.category or '-':10}] "
              f"器件参数 {n_params} / 引脚 {n_pins}(参数 {n_pin_params})  {rule_a} {rule_b} {rule_c}")

    print()
    print("== 出处检查 ==")
    if problems:
        print(f"发现 {len(problems)} 个问题：")
        for x in problems:
            print(f"  ✗ {x}")
    else:
        print(f"全部 {value_count} 个数值均带完整出处（文档/页码/表格/原文）")
    print()
    return 0 if not problems else 1


def report_coverage(lib: Library, netlist_path: Path) -> int:
    try:
        text = netlist_path.read_text(encoding="utf-8")
        nl = parse_netlist_json(text)
        raw = json.loads(text)
    except (NetlistFormatError, json.JSONDecodeError) as e:
        print(f"网表读取失败: {e}")
        return 2

    parts: dict[str, str] = {}
    for comp in (raw.get("components") or {}).values():
        props = (comp or {}).get("props") or {}
        des, part = props.get("Designator"), props.get("Supplier Part")
        if des and part:
            parts[str(des)] = str(part)

    print(f"== 工程覆盖率: {netlist_path.name} ==")
    print(f"网络 {len(nl.nets)} 个 / 引脚 {sum(len(v) for v in nl.nets.values())} 个")
    print(f"器件 {len(parts)} 个，其中已建库 {sum(1 for p in parts.values() if lib.get(p))} 个")
    print()

    missing = sorted({p for p in parts.values() if not lib.get(p)})
    if missing:
        print(f"缺规格的器件（{len(missing)} 个）：")
        for p in missing:
            des = [d for d, q in parts.items() if q == p]
            print(f"  {p:10} 用于 {', '.join(sorted(des))}")
        print()

    checkable = 0
    total = 0
    for net, pins in nl.nets.items():
        for pin in pins:
            total += 1
            part = parts.get(pin.designator)
            if part and lib.spec(part, pin.pin_name or pin.pin_number, "vin_abs_max"):
                checkable += 1
    print(f"规则 A 可判定的引脚: {checkable}/{total}"
          + (f" ({checkable / total * 100:.0f}%)" if total else ""))
    return 0


def main(argv: list[str]) -> int:
    lib = Library()
    lib.load_dir(ROOT / "data" / "parts")
    rc = report_library(lib)
    if len(argv) > 1:
        rc = max(rc, report_coverage(lib, Path(argv[1])))
    return rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

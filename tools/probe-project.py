#!/usr/bin/env python3
"""探针：在真实 .eprj3 工程上跑一遍，报告它到底长什么样。

目的不是抽取数据，而是**消除猜测**。官方文档说 .eprj3 是文件夹工程、
.esch2 是每行一条 JSON 的记录流，但字段名、DOCHEAD 的字段位置、
COMPONENT 的属性是内嵌还是独立 ATTR 记录——这些都随版本变化。

用法（在你自己的 Linux 机器上）：

    python3 tools/probe-project.py ~/path/to/MyBoard/MyBoard.eprj3

    # 也支持直接给 .eprj3 目录的父目录，或散装的 .esch2
    python3 tools/probe-project.py ~/path/to/MyBoard

输出是给人看的中文报告 + 一份 JSON，把 JSON 贴回来即可。
不会修改工程的任何文件。
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.extract.records import (  # noqa: E402
    RecordFormatError,
    SOURCE_SUFFIXES,
    parse_file,
)
from src.extract.project import build_project  # noqa: E402

MAX_SAMPLES = 3


def _shorten(obj, limit: int = 600) -> str:
    s = json.dumps(obj, ensure_ascii=False, sort_keys=True)
    return s if len(s) <= limit else s[:limit] + f"… (+{len(s)-limit} 字符)"


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2

    target = Path(argv[1]).expanduser().resolve()
    if not target.exists():
        print(f"路径不存在: {target}")
        return 2

    report: dict = {"target": str(target)}

    # 情况一：给的是单个源文件
    if target.is_file() and target.suffix.lower() in SOURCE_SUFFIXES:
        roots = [target.parent]
        report["mode"] = "single-file"
    else:
        roots = [target]
        report["mode"] = "project-dir"

    # 目录清单
    print(f"目标: {target}")
    print(f"模式: {report['mode']}\n")

    if target.is_dir():
        entries = sorted(p.name for p in target.iterdir())
        print("== 顶层内容 ==")
        for e in entries[:40]:
            full = target / e
            kind = "dir" if full.is_dir() else "file"
            print(f"  [{kind}] {e}")
        if len(entries) > 40:
            print(f"  … 共 {len(entries)} 项")
        print()

        srcs = [p for p in target.rglob("*") if p.suffix.lower() in SOURCE_SUFFIXES]
        print(f"== 源文件：{len(srcs)} 个 ==")
        for p in srcs[:30]:
            rel = p.relative_to(target)
            print(f"  {rel}  ({p.stat().st_size:,} 字节)")
        if len(srcs) > 30:
            print(f"  … 共 {len(srcs)} 个")
        print()

    # 逐个文件解析
    print("== 逐文件解析 ==")
    report["files"] = []
    for root in roots:
        for p in sorted(root.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in SOURCE_SUFFIXES:
                continue
            frec: dict = {"file": str(p), "name": p.name, "suffix": p.suffix}
            try:
                sf = parse_file(p, strict=True)
            except RecordFormatError as e:
                print(f"  [解析失败] {p.name}: {e}")
                frec["error"] = str(e)
                # 退一步：非严格模式看能不能读出多少
                try:
                    sf2 = parse_file(p, strict=False)
                    frec["parsed_lenient"] = {
                        "documents": len(sf2.documents),
                        "orphans": len(sf2.orphans),
                    }
                    print(
                        f"            宽松模式读到 {len(sf2.documents)} 个文档段、"
                        f"{len(sf2.orphans)} 条游离记录"
                    )
                except Exception as e2:  # noqa: BLE001
                    frec["parsed_lenient_error"] = str(e2)
                report["files"].append(frec)
                continue

            doc_types = sf.doc_types
            print(f"  {p.name}")
            print(f"    文档段({len(doc_types)}): {' -> '.join(doc_types[:12])}"
                  + (" …" if len(doc_types) > 12 else ""))
            frec["documents"] = [
                {
                    "doc_type": d.doc_type,
                    "uuid": d.uuid,
                    "record_count": len(d.records),
                    "types": dict(Counter(r.type for r in d.records).most_common(20)),
                }
                for d in sf.documents
            ]
            frec["orphans"] = len(sf.orphans)

            # 记录类型总览
            allc = Counter(r.type for r in sf.all_records())
            print(f"    记录类型: {dict(allc.most_common(15))}")
            frec["type_counts"] = dict(allc)

            # 每类取样本（这是最有价值的部分）
            samples: dict = {}
            seen: Counter = Counter()
            for d in sf.documents:
                for r in d.records:
                    if seen[r.type] < MAX_SAMPLES:
                        samples.setdefault(r.type, []).append(
                            {"id": r.id, "ticket": r.ticket, "body": r.body}
                        )
                        seen[r.type] += 1
            frec["samples"] = samples

            # COMPONENT 的属性结构：内嵌还是独立 ATTR？
            comp_keys: set = set()
            attr_parents = 0
            for d in sf.documents:
                for r in d.records:
                    if r.type == "COMPONENT":
                        comp_keys |= set(r.body.keys())
                    elif r.type == "ATTR" and isinstance(r.body.get("parentId"), str):
                        attr_parents += 1
            if comp_keys:
                frec["component_body_keys"] = sorted(comp_keys)
                print(f"    COMPONENT body 字段: {sorted(comp_keys)}")
                print(f"    带 parentId 的独立 ATTR 记录: {attr_parents} 条")
            print()

            report["files"].append(frec)

    # 用抽取层跑一遍，看能不能真的拿到器件
    if target.is_dir():
        print("== 抽取层试跑 ==")
        try:
            proj = build_project(target)
            summ = proj.summary()
            print(json.dumps(summ, ensure_ascii=False, indent=2))
            report["extract"] = summ
            if proj.components:
                print("\n  抽到的前 10 个器件:")
                for i, (des, c) in enumerate(sorted(proj.components.items())):
                    if i >= 10:
                        break
                    print(f"    {des}: {_shorten(c.attributes, 200)}")
        except Exception as e:  # noqa: BLE001
            print(f"  抽取层异常: {type(e).__name__}: {e}")
            report["extract_error"] = f"{type(e).__name__}: {e}"

    # 落盘 JSON
    out = Path("probe-report.json")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n报告已写入: {out.resolve()}")
    print("把这个 JSON 文件贴回来（或直接贴上面的终端输出）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

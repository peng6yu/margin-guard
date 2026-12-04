#!/usr/bin/env python3
"""生成一个符合官方 CLI 文档所描述格式的 .eprj3 文件夹工程，用于测试。

重要：这是**测试夹具**，不是真实工程。它的字段结构抄自
cli-for-ai.md 第 9.5 节的示例，只用来验证解析器逻辑。
真实字段可能不同——这正是 tools/probe-project.py 存在的理由。

用法：
    python3 tests/make_fixture.py /tmp/fixture-proj
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

random.seed(20261204)


def rid() -> str:
    return "".join(random.choice("0123456789abcdef") for _ in range(16))


class Rec:
    def __init__(self) -> None:
        self.ticket = 0

    def line(self, rtype: str, body: dict, **shell_extra) -> str:
        self.ticket += 1
        shell = {"type": rtype, "ticket": self.ticket, "id": rid()}
        shell.update(shell_extra)
        return f"{json.dumps(shell, ensure_ascii=False)}||{json.dumps(body, ensure_ascii=False)}|\n"

    def dochead(self, doc_type: str, uuid: str) -> str:
        self.ticket += 1
        shell = {"type": "DOCHEAD", "ticket": self.ticket, "id": uuid,
                 "docType": doc_type, "uuid": uuid}
        return f"{json.dumps(shell, ensure_ascii=False)}||{{}}|\n"


DEVICES = [
    # designator, value, lcsc, footprint, symbol_uuid, device_uuid
    ("U1", "TPS54331", "C9864", "SOIC-8", "a" * 16, "b" * 16),
    ("C1", "10uF/25V", "C15850", "0603", "c" * 16, "d" * 16),
    ("C2", "100nF/50V", "C14663", "0402", "c" * 16, "e" * 16),
    ("R1", "10k", "C25804", "0402", "f" * 16, "1" * 16),
    ("R2", "3.3k", "C25344", "0402", "f" * 16, "2" * 16),
    ("D1", "SS34", "C8678", "SMA", "3" * 16, "4" * 16),
    ("L1", "10uH", "C40842", "CD54", "5" * 16, "6" * 16),
    ("U2", "AMS1117-3.3", "C6186", "SOT-223", "7" * 16, "8" * 16),
]


def make(target: Path) -> None:
    sch_dir = target / "sch" / "Schematic1"
    pcb_dir = target / "pcb"
    sch_dir.mkdir(parents=True, exist_ok=True)
    pcb_dir.mkdir(parents=True, exist_ok=True)

    name = target.name

    # ---- 原理图 ----
    r = Rec()
    out = []
    out.append(r.dochead("SYMBOL", "1111111111111111"))
    out.append(r.line("META", {"title": "A4 sheet"}))
    for i, (des, *_rest) in enumerate(DEVICES):
        out.append(r.dochead("SYMBOL", f"{i:016x}"))
        out.append(r.line("META", {"title": des}))
        out.append(r.line("PART", {"partId": f"{des}.1", "name": des}))
    for i, (_d, _v, _l, fp, sym, dev) in enumerate(DEVICES):
        out.append(r.dochead("FOOTPRINT", f"f{i:015x}"))
        out.append(r.line("META", {"title": fp}))
    for i, (des, _v, _l, _fp, sym, dev) in enumerate(DEVICES):
        out.append(r.dochead("DEVICE", dev))
        out.append(r.line("META", {"title": des}))
    out.append(r.dochead("BLOB", "BLOB"))
    out.append(r.dochead("SCH_PAGE", "2222222222222222"))

    # 器件实例 + 独立 ATTR 记录
    for i, (des, val, lcsc, fp, sym, dev) in enumerate(DEVICES):
        cid = f"{i:x}" * 16
        out.append(r.line("COMPONENT", {
            "partId": f"{des}.1", "x": 400 + i * 100, "y": 610,
            "rotation": 0, "isMirror": False,
            "attrs": {"Footprints": "[]", "Devices": "[]", "DeviceName": None,
                      "FootprintName": None, "pinClass": {},
                      "differentialPairClass": {}, "Symbols": "[]"},
            "zIndex": 4, "yAxisDirection": "up",
        }, id=cid))
        for key, value in [
            ("Symbol", sym), ("Device", dev), ("Designator", des),
            ("Value", val), ("Manufacturer Part", val.split("/")[0]),
            ("Supplier", "LCSC"), ("Supplier Part", lcsc),
        ]:
            out.append(r.line("ATTR", {
                "x": 410, "y": 610, "rotation": 0, "color": None,
                "fontFamily": None, "fontSize": None, "fontWeight": None,
                "italic": None, "underline": None, "align": None,
                "value": value, "keyVisible": None, "valueVisible": None,
                "key": key, "fillColor": None, "parentId": cid,
                "zIndex": 2, "yAxisDirection": "up",
            }))
    (sch_dir / "P1.esch2").write_text("".join(out), encoding="utf-8")

    # ---- PCB ----
    r2 = Rec()
    out = []
    out.append(r2.dochead("PCB", "3333333333333333"))
    out.append(r2.line("META", {"title": name}))
    # 板框
    out.append(r2.line("POLY", {
        "partitionId": "", "groupId": 0, "netName": "", "layerId": 11,
        "width": 10, "path": [40, -340, "L", 400, -340, 400, -120, 40, -120, 40, -340],
        "locked": False, "zIndex": -1, "polyType": "NORMAL",
    }))
    for net in ("VBUS", "GND", "3V3", "SW", "FB"):
        out.append(r2.line("NET", {
            "netType": None, "specialColor": None, "retLine": True,
            "differentialName": None, "isPositiveNet": False,
            "equalLengthGroupName": None,
        }, id=json.dumps(["NET", net])))
    for i, (des, *_r) in enumerate(DEVICES):
        cid = f"{i:x}" * 16
        out.append(r2.line("COMPONENT", {
            "partitionId": "", "groupId": 0, "layerId": 1,
            "x": 307.15 + i * 20, "y": -222.71, "angle": 0,
            "attrs": {"Reuse Block": "", "Group ID": "", "Channel ID": "$1I5",
                      "Unique ID": f"g{i}",
                      "DeviceName": json.dumps({"name": des, "source": "",
                                                "uuid": "b" * 16})},
            "locked": False, "zIndex": -1, "pinSwap": False,
            "pinSwapInfo": {}, "footprintPrimitives": True,
        }, id=cid))
        out.append(r2.line("ATTR", {
            "parentId": cid, "layerId": 3, "key": "Designator",
            "value": des, "x": 341.16, "y": -165.18, "angle": 0,
        }, id=cid + "e16"))
    (pcb_dir / f"{name}.epcb2").write_text("".join(out), encoding="utf-8")

    # ---- 索引文件 ----
    (target / f"{name}.eprj3").write_text(
        json.dumps({"name": name, "version": "4.1.123", "docType": "PROJECT"},
                   ensure_ascii=False),
        encoding="utf-8",
    )

    print(f"夹具已生成: {target}")
    for p in sorted(target.rglob("*")):
        if p.is_file():
            print(f"  {p.relative_to(target)}  ({p.stat().st_size:,} 字节)")


if __name__ == "__main__":
    dest = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/fixture-proj")
    make(dest)

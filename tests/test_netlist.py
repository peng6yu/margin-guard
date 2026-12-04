#!/usr/bin/env python3
"""网表解析的单元测试。

夹具取自 lceda-pro 4.1.123 真实输出的 JLCEDA 格式网表（已裁剪）。
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.extract.netlist import (  # noqa: E402
    NetlistFormatError,
    parse_netlist_json,
)


def _real_netlist(components: dict) -> str:
    return json.dumps({
        "version": "2.0.0",
        "projectId": "9ba1b08a",
        "components": components,
    }, ensure_ascii=False)


U1 = {
    "props": {"Designator": "U1", "Supplier Part": "C7593"},
    "pinInfoMap": {
        "1": {"name": "GND", "number": "1", "net": ""},
        "7": {"name": "DISCH", "number": "7", "net": ""},
        "8": {"name": "VCC", "number": "8", "net": "VCC_24V"},
    },
}
R1 = {
    "props": {"Designator": "R1", "Supplier Part": "C25804"},
    "pinInfoMap": {
        "1": {"name": "1", "number": "1", "net": "VCC_24V"},
        "2": {"name": "2", "number": "2", "net": ""},
    },
}


class TestParseNetlist(unittest.TestCase):
    def test_nets_are_inverted_index(self):
        """网表原始结构是「器件→引脚→网络」，解析后要反转成「网络→引脚」。"""
        nl = parse_netlist_json(_real_netlist({"gge1": U1, "gge2": R1}))
        self.assertEqual(nl.net_names, ["VCC_24V"])
        pins = nl.pins_on("VCC_24V")
        got = {(p.designator, p.pin_number) for p in pins}
        self.assertEqual(got, {("U1", "8"), ("R1", "1")})

    def test_unconnected_pins_are_floating_not_a_net(self):
        """空字符串网络表示未连接，不能聚成一个「空名字的网络」。"""
        nl = parse_netlist_json(_real_netlist({"gge1": U1, "gge2": R1}))
        self.assertNotIn("", nl.nets)
        floating = {(p.designator, p.pin_number) for p in nl.floating}
        self.assertEqual(floating, {("U1", "1"), ("U1", "7"), ("R1", "2")})

    def test_pin_name_preserved(self):
        nl = parse_netlist_json(_real_netlist({"gge1": U1}))
        vcc = next(p for p in nl.pins_on("VCC_24V") if p.designator == "U1")
        self.assertEqual(vcc.pin_name, "VCC")

    def test_component_keys_mapping(self):
        nl = parse_netlist_json(_real_netlist({"gge1": U1, "gge2": R1}))
        self.assertEqual(nl.component_keys, {"U1": "gge1", "R1": "gge2"})

    def test_empty_text_raises_with_actionable_message(self):
        """文档未激活时编辑器返回空串；必须报错并说明原因，不能静默返回空表。"""
        with self.assertRaises(NetlistFormatError) as ctx:
            parse_netlist_json("")
        self.assertIn("openDocument", str(ctx.exception))

    def test_missing_components_field_raises(self):
        with self.assertRaises(NetlistFormatError):
            parse_netlist_json(json.dumps({"version": "2.0.0"}))

    def test_invalid_json_raises(self):
        with self.assertRaises(NetlistFormatError):
            parse_netlist_json("{not json")

    def test_component_without_pin_map_is_skipped_gracefully(self):
        nl = parse_netlist_json(_real_netlist({
            "gge1": {"props": {"Designator": "U1"}},
            "gge2": R1,
        }))
        self.assertEqual(nl.component_keys["U1"], "gge1")
        self.assertEqual(nl.net_names, ["VCC_24V"])

    def test_empty_project_reports_diagnostic(self):
        nl = parse_netlist_json(_real_netlist({}))
        self.assertTrue(nl.diagnostics)


if __name__ == "__main__":
    unittest.main(verbosity=2)

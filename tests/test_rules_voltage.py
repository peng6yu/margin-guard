#!/usr/bin/env python3
"""规则 A（绝对最大额定越限）的单元测试。

覆盖四种判定，特别关注「无法判定」不能被当成通过。
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.extract.netlist import parse_netlist_json  # noqa: E402
from src.knowledge.library import Library  # noqa: E402
from src.rules.base import Severity, margin_pct  # noqa: E402
from src.rules.netvoltage import voltage_from_net_name  # noqa: E402
from src.rules.voltage_domain import check_absolute_max  # noqa: E402

SRC = {"doc": "sa555.pdf", "page": 4, "table": "5.1 绝对最大额定值",
       "excerpt": "VCC ... 18 V"}


def make_library(pins: dict) -> Library:
    lib = Library()
    lib.add({"part": "C7593", "manufacturer_part": "NE555DR", "pins": pins})
    return lib


FULL_PINS = {
    "VCC": {
        "vin_abs_max": {"value": 18.0, "unit": "V", "source": SRC},
        "vin_rec_max": {"value": 16.0, "unit": "V", "source": SRC},
    }
}


def netlist_with(net: str, designator: str = "U1", pin_name: str = "VCC",
                 pin_number: str = "8") -> object:
    return parse_netlist_json(json.dumps({
        "components": {
            "gge1": {
                "props": {"Designator": designator, "Supplier Part": "C7593"},
                "pinInfoMap": {
                    pin_number: {"name": pin_name, "number": pin_number, "net": net}
                },
            }
        }
    }))


class TestVoltageInference(unittest.TestCase):
    def test_common_forms(self):
        self.assertEqual(voltage_from_net_name("VCC_24V"), 24.0)
        self.assertEqual(voltage_from_net_name("3V3"), 3.3)
        self.assertEqual(voltage_from_net_name("1V8"), 1.8)
        self.assertEqual(voltage_from_net_name("5V"), 5.0)

    def test_ambiguous_returns_none(self):
        """没有数字的网络名不能猜。"""
        for name in ("VCC", "VBUS", "GND", "VIN", ""):
            with self.subTest(name=name):
                self.assertIsNone(voltage_from_net_name(name))


class TestRuleA(unittest.TestCase):
    def _run(self, net, pins=None, part_map=None, voltages=None):
        return check_absolute_max(
            netlist_with(net),
            make_library(pins if pins is not None else FULL_PINS),
            designator_to_part=part_map if part_map is not None else {"U1": "C7593"},
            net_voltages=voltages,
        )

    def test_over_abs_max_is_error(self):
        v = self._run("VCC_24V")
        self.assertEqual(len(v), 1)
        self.assertIs(v[0].severity, Severity.ERROR)
        self.assertEqual(v[0].measured, 24.0)
        self.assertEqual(v[0].limit, 18.0)
        self.assertLess(v[0].margin_pct, 0)

    def test_within_recommended_is_silent(self):
        """5V 在 4.5~16V 推荐范围内，应该什么都不报。"""
        self.assertEqual(self._run("VCC_5V"), [])

    def test_between_recommended_and_abs_max_is_warning(self):
        """17V 超过推荐上限 16V 但没超绝对最大 18V，是警告不是错误。"""
        v = self._run("VCC_17V")
        self.assertEqual(len(v), 1)
        self.assertIs(v[0].severity, Severity.WARNING)
        self.assertEqual(v[0].limit, 16.0)

    def test_unknown_net_voltage_is_undetermined_not_pass(self):
        """网络名推不出电压时必须报无法判定，绝不能算通过。"""
        v = self._run("VBUS")
        self.assertEqual(len(v), 1)
        self.assertIs(v[0].severity, Severity.UNDETERMINED)
        self.assertFalse(v[0].is_problem)

    def test_missing_spec_is_undetermined(self):
        v = self._run("VCC_24V", pins={"OUT": FULL_PINS["VCC"]})
        self.assertEqual(len(v), 1)
        self.assertIs(v[0].severity, Severity.UNDETERMINED)

    def test_missing_part_mapping_is_undetermined(self):
        v = self._run("VCC_24V", part_map={})
        self.assertEqual(len(v), 1)
        self.assertIs(v[0].severity, Severity.UNDETERMINED)

    def test_explicit_voltage_overrides_name_inference(self):
        """调用方明确了电压时，以它为准，即使网络名里没有数字。"""
        v = self._run("VBUS", voltages={"VBUS": 24.0})
        self.assertEqual(len(v), 1)
        self.assertIs(v[0].severity, Severity.ERROR)

    def test_range_spec_uses_upper_bound(self):
        """规格写成区间时，规则 A 用上限比较，不能因为读 .num 崩掉。"""
        pins = {"VCC": {
            "vin_abs_max": {"kind": "range", "min": -0.5, "max": 6.0,
                            "unit": "V", "source": SRC},
        }}
        v = self._run("VCC_12V", pins=pins)
        self.assertEqual(len(v), 1)
        self.assertIs(v[0].severity, Severity.ERROR)
        self.assertEqual(v[0].limit, 6.0)

    def test_curve_spec_is_undetermined_not_crash(self):
        """曲线形态没有单一上限，规则 A 应报无法判定而不是拿最大点硬判。"""
        pins = {"VCC": {
            "vin_abs_max": {"kind": "curve", "unit": "%", "x_unit": "V",
                            "points": [[0, 100], [10, 35]], "source": SRC},
        }}
        v = self._run("VCC_24V", pins=pins)
        self.assertEqual(len(v), 1)
        self.assertIs(v[0].severity, Severity.UNDETERMINED)

    def test_depends_on_is_undetermined(self):
        """限值依赖别的参数时（LM393 Note 1），不能按静态值放行。"""
        pins = {"IN+": {
            "vin_abs_max": {"value": 36.0, "unit": "V", "depends_on": "VCC",
                            "source": SRC},
        }}
        v = check_absolute_max(
            netlist_with("VCC_12V", pin_name="IN+", pin_number="3"),
            make_library(pins),
            designator_to_part={"U1": "C7593"},
        )
        self.assertEqual(len(v), 1)
        self.assertIs(v[0].severity, Severity.UNDETERMINED)
        self.assertIn("VCC", v[0].message)

    def test_capacitor_uses_device_voltage_rating(self):
        """电容没有引脚级绝对最大，退一步用器件级 voltage_rating。"""
        lib = Library()
        lib.add({
            "part": "C14663", "manufacturer_part": "CC0603KRX7R9BB104",
            "category": "capacitor",
            "parameters": {"voltage_rating": {"value": 50.0, "unit": "V", "source": SRC}},
        })
        v = check_absolute_max(
            netlist_with("VCC_60V", pin_name="1", pin_number="1"),
            lib, designator_to_part={"U1": "C14663"},
        )
        self.assertEqual(len(v), 1)
        self.assertIs(v[0].severity, Severity.ERROR)
        self.assertEqual(v[0].limit, 50.0)

    def test_capacitor_within_rating_is_silent(self):
        lib = Library()
        lib.add({
            "part": "C14663", "manufacturer_part": "CC0603KRX7R9BB104",
            "category": "capacitor",
            "parameters": {"voltage_rating": {"value": 50.0, "unit": "V", "source": SRC}},
        })
        v = check_absolute_max(
            netlist_with("VCC_24V", pin_name="1", pin_number="1"),
            lib, designator_to_part={"U1": "C14663"},
        )
        self.assertEqual(v, [])

    def test_violation_carries_source(self):
        """每条判定都必须带出处，评审时要能追回 datasheet。"""
        v = self._run("VCC_24V")
        self.assertEqual(v[0].source["page"], 4)
        self.assertIn("绝对最大额定", v[0].source["table"])

    def test_detail_explains_where_voltage_came_from(self):
        v = self._run("VCC_24V")
        self.assertIn("VCC_24V", v[0].detail)
        self.assertIn("24.0V", v[0].detail)

    def test_multiple_pins_on_same_net_all_checked(self):
        nl = parse_netlist_json(json.dumps({
            "components": {
                "gge1": {"props": {"Designator": "U1", "Supplier Part": "C7593"},
                         "pinInfoMap": {"8": {"name": "VCC", "number": "8", "net": "VCC_24V"}}},
                "gge2": {"props": {"Designator": "U2", "Supplier Part": "C7593"},
                         "pinInfoMap": {"8": {"name": "VCC", "number": "8", "net": "VCC_24V"}}},
            }
        }))
        v = check_absolute_max(nl, make_library(FULL_PINS),
                               designator_to_part={"U1": "C7593", "U2": "C7593"})
        self.assertEqual(len(v), 2)
        self.assertEqual({x.designator for x in v}, {"U1", "U2"})

    def test_floating_pins_are_not_checked(self):
        """未连接的引脚不参与电压判定（那是 DRC 的活）。"""
        nl = parse_netlist_json(json.dumps({
            "components": {
                "gge1": {"props": {"Designator": "U1", "Supplier Part": "C7593"},
                         "pinInfoMap": {"8": {"name": "VCC", "number": "8", "net": ""}}},
            }
        }))
        v = check_absolute_max(nl, make_library(FULL_PINS),
                               designator_to_part={"U1": "C7593"})
        self.assertEqual(v, [])


class TestMargin(unittest.TestCase):
    def test_positive_when_under_limit(self):
        self.assertAlmostEqual(margin_pct(5, 18), 72.222, places=2)

    def test_negative_when_over_limit(self):
        self.assertAlmostEqual(margin_pct(24, 18), -33.333, places=2)

    def test_exactly_at_limit_is_zero(self):
        self.assertAlmostEqual(margin_pct(18, 18), 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

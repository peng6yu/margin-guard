#!/usr/bin/env python3
"""L2 知识层的单元测试。

重点验证「无出处拒绝入库」这条防幻觉规则。
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.knowledge.library import (  # noqa: E402
    Library,
    SpecError,
    Source,
)

GOOD_SOURCE = {
    "doc": "sa555.pdf",
    "page": 4,
    "table": "5.1 绝对最大额定值",
    "excerpt": "VCC 电源电压(2) ... 最大值 18 V",
}


def part_doc(**overrides) -> dict:
    doc = {
        "part": "C7593",
        "manufacturer_part": "NE555DR",
        "pins": {
            "VCC": {
                "vin_abs_max": {
                    "value": 18.0,
                    "unit": "V",
                    "source": dict(GOOD_SOURCE),
                }
            }
        },
    }
    doc.update(overrides)
    return doc


class TestSource(unittest.TestCase):
    def test_complete_source_ok(self):
        s = Source.from_dict(GOOD_SOURCE)
        self.assertEqual(s.page, 4)

    def test_missing_field_rejected(self):
        for field in ("doc", "page", "table", "excerpt"):
            bad = {k: v for k, v in GOOD_SOURCE.items() if k != field}
            with self.subTest(missing=field):
                with self.assertRaises(SpecError):
                    Source.from_dict(bad)

    def test_empty_string_rejected(self):
        bad = dict(GOOD_SOURCE, table="   ")
        with self.assertRaises(SpecError):
            Source.from_dict(bad)

    def test_page_must_be_positive_int(self):
        for bad_page in (0, -1, "4", 4.0, True):
            with self.subTest(page=bad_page):
                with self.assertRaises(SpecError):
                    Source.from_dict(dict(GOOD_SOURCE, page=bad_page))


class TestLibrary(unittest.TestCase):
    def test_add_valid_part(self):
        lib = Library()
        lib.add(part_doc())
        self.assertEqual(lib.spec("C7593", "VCC", "vin_abs_max").num, 18.0)

    def test_unknown_part_returns_none(self):
        lib = Library()
        self.assertIsNone(lib.spec("C0000", "VCC", "vin_abs_max"))

    def test_unknown_param_returns_none(self):
        """缺失参数必须返回 None 让上层报「无法判定」，不能编一个默认值。"""
        lib = Library()
        lib.add(part_doc())
        self.assertIsNone(lib.spec("C7593", "VCC", "does_not_exist"))
        self.assertIsNone(lib.spec("C7593", "OUT", "vin_abs_max"))

    def test_spec_without_source_rejected(self):
        doc = part_doc()
        del doc["pins"]["VCC"]["vin_abs_max"]["source"]
        with self.assertRaises(SpecError):
            Library().add(doc)

    def test_spec_source_missing_page_rejected(self):
        doc = part_doc()
        del doc["pins"]["VCC"]["vin_abs_max"]["source"]["page"]
        with self.assertRaises(SpecError):
            Library().add(doc)

    def test_non_numeric_value_rejected(self):
        doc = part_doc()
        doc["pins"]["VCC"]["vin_abs_max"]["value"] = "18V"
        with self.assertRaises(SpecError):
            Library().add(doc)

    def test_bool_is_not_a_number(self):
        doc = part_doc()
        doc["pins"]["VCC"]["vin_abs_max"]["value"] = True
        with self.assertRaises(SpecError):
            Library().add(doc)

    def test_missing_part_id_rejected(self):
        doc = part_doc()
        del doc["part"]
        with self.assertRaises(SpecError):
            Library().add(doc)

    def test_bad_file_does_not_break_directory_load(self):
        """一个坏文件不应让整个库加载失败，但必须留下诊断。"""
        with tempfile.TemporaryDirectory() as d:
            good = Path(d) / "good.json"
            good.write_text(json.dumps(part_doc()), encoding="utf-8")
            bad = Path(d) / "bad.json"
            bad.write_text(json.dumps({"part": "C1", "pins": {"X": {"p": {"value": 1}}}}),
                           encoding="utf-8")
            lib = Library()
            lib.load_dir(d)
        self.assertIsNotNone(lib.get("C7593"))
        self.assertTrue(any("bad.json" in x for x in lib.diagnostics))

    def test_missing_directory_reports_diagnostic(self):
        lib = Library()
        lib.load_dir("/nonexistent/parts/xyz")
        self.assertTrue(lib.diagnostics)


class TestRealData(unittest.TestCase):
    """真实 datasheet 数据必须能加载，且出处可追溯。"""

    def test_ne555_entry_loads_with_source(self):
        root = Path(__file__).resolve().parent.parent / "data" / "parts"
        lib = Library()
        lib.load_dir(root)
        spec = lib.spec("C7593", "VCC", "vin_abs_max")
        self.assertIsNotNone(spec)
        self.assertEqual(spec.num, 18.0)
        self.assertEqual(spec.source.page, 4)
        self.assertIn("绝对最大额定", spec.source.table)

    def test_absolute_max_exceeds_recommended_max(self):
        """这两个值不能混用：推荐上限 16V，绝对最大 18V。"""
        root = Path(__file__).resolve().parent.parent / "data" / "parts"
        lib = Library()
        lib.load_dir(root)
        abs_max = lib.spec("C7593", "VCC", "vin_abs_max")
        rec_max = lib.spec("C7593", "VCC", "vin_rec_max")
        self.assertIsNotNone(abs_max)
        self.assertIsNotNone(rec_max)
        self.assertGreater(abs_max.num, rec_max.num)


class TestValueKinds(unittest.TestCase):
    """三种值形态：规则 A 用 scalar，B 用 curve，C 用 range/curve。"""

    def _v(self, raw: dict):
        from src.knowledge.library import Value
        return Value.from_dict(dict(raw, source=dict(GOOD_SOURCE)))

    def test_scalar(self):
        v = self._v({"value": 18.0, "unit": "V"})
        self.assertEqual(v.kind, "scalar")
        self.assertEqual(v.num, 18.0)

    def test_legacy_scalar_without_kind_still_works(self):
        """旧格式（只有 value/unit/source）必须继续能读。"""
        v = self._v({"value": 16.0, "unit": "V"})
        self.assertEqual(v.num, 16.0)

    def test_range(self):
        v = self._v({"kind": "range", "min": 4.5, "max": 16.0, "unit": "V"})
        self.assertEqual((v.lo, v.hi), (4.5, 16.0))

    def test_range_min_greater_than_max_rejected(self):
        with self.assertRaises(SpecError):
            self._v({"kind": "range", "min": 16.0, "max": 4.5, "unit": "V"})

    def test_curve(self):
        v = self._v({"kind": "curve", "unit": "%", "x_unit": "V",
                     "points": [[0, 100], [10, 35], [25, 12]]})
        self.assertEqual(v.kind, "curve")
        self.assertEqual(len(v.points), 3)

    def test_curve_requires_ascending_x(self):
        with self.assertRaises(SpecError):
            self._v({"kind": "curve", "unit": "%",
                     "points": [[25, 12], [10, 35]]})

    def test_curve_interpolation(self):
        """DC-Bias 曲线：10V 处 35%，25V 处 12%。"""
        v = self._v({"kind": "curve", "unit": "%", "x_unit": "V",
                     "points": [[0, 100], [10, 35], [25, 12]]})
        self.assertAlmostEqual(v.at(10), 35.0)
        self.assertAlmostEqual(v.at(0), 100.0)
        # 中点线性插值
        self.assertAlmostEqual(v.at(17.5), (35 + 12) / 2)

    def test_curve_clamps_beyond_ends(self):
        v = self._v({"kind": "curve", "unit": "%", "x_unit": "V",
                     "points": [[10, 35], [25, 12]]})
        self.assertAlmostEqual(v.at(5), 35.0)     # 低于端点取左端
        self.assertAlmostEqual(v.at(40), 12.0)    # 高于端点取右端

    def test_curve_point_must_be_pair(self):
        for bad in ([[10], [25, 12]], [[10, 35, 1]], [["a", 1]]):
            with self.subTest(points=bad):
                with self.assertRaises(SpecError):
                    self._v({"kind": "curve", "unit": "%", "points": bad})

    def test_upper_limit_for_scalar_and_range(self):
        """规则层拿上限做比较，不用自己分辨形态。"""
        s = self._v({"value": 18.0, "unit": "V"})
        r = self._v({"kind": "range", "min": 4.5, "max": 16.0, "unit": "V"})
        self.assertEqual(s.upper_limit(), 18.0)
        self.assertEqual(r.upper_limit(), 16.0)

    def test_upper_limit_for_curve_is_none(self):
        """曲线没有单一上限——返回 None 让规则层报「无法判定」，不硬取最大点。"""
        v = self._v({"kind": "curve", "unit": "%", "x_unit": "V",
                     "points": [[0, 100], [10, 35]]})
        self.assertIsNone(v.upper_limit())

    def test_condition_parsed_as_strings(self):
        """测试条件统一存字符串：0.8A / ≤36V / TA=25℃ 混在一张表里，不强行结构化。"""
        v = self._v({"value": 1.3, "unit": "V",
                     "condition": {"IOUT": "0.8A", "TA": "25℃"}})
        self.assertEqual(dict(v.condition), {"IOUT": "0.8A", "TA": "25℃"})

    def test_condition_absent_is_empty(self):
        v = self._v({"value": 18.0, "unit": "V"})
        self.assertEqual(v.condition, ())

    def test_condition_must_be_object(self):
        with self.assertRaises(SpecError):
            self._v({"value": 1.0, "unit": "V", "condition": "IOUT=0.8A"})

    def test_depends_on(self):
        """条件式限值：LM393 输入绝对最大额定随 VCC 变化。"""
        v = self._v({"value": 36.0, "unit": "V", "depends_on": "VCC"})
        self.assertEqual(v.depends_on, "VCC")

    def test_depends_on_must_be_string(self):
        with self.assertRaises(SpecError):
            self._v({"value": 36.0, "unit": "V", "depends_on": 5})

    def test_unknown_kind_rejected(self):
        with self.assertRaises(SpecError):
            self._v({"kind": "matrix", "unit": "%"})


class TestParameters(unittest.TestCase):
    """器件级参数（不挂引脚）：规则 B 的电容需要。"""

    def test_device_level_parameters_load(self):
        lib = Library()
        lib.add({
            "part": "C14663", "category": "capacitor",
            "parameters": {
                "capacitance": {"value": 100e-9, "unit": "F",
                                "source": dict(GOOD_SOURCE)},
                "dc_bias_curve": {
                    "kind": "curve", "unit": "%", "x_unit": "V",
                    "points": [[0, 100], [10, 35], [25, 12]],
                    "source": dict(GOOD_SOURCE),
                },
            },
        })
        cap = lib.parameter("C14663", "capacitance")
        self.assertAlmostEqual(cap.num, 100e-9)
        curve = lib.parameter("C14663", "dc_bias_curve")
        self.assertAlmostEqual(curve.at(10), 35.0)
        self.assertEqual(lib.get("C14663").category, "capacitor")

    def test_part_without_pins_is_valid(self):
        """纯阻容可以只有器件级参数，没有 pins。"""
        lib = Library()
        lib.add({"part": "C1", "parameters": {
            "capacitance": {"value": 1e-6, "unit": "F",
                            "source": dict(GOOD_SOURCE)}}})
        self.assertIsNotNone(lib.get("C1"))
        self.assertEqual(lib.get("C1").pins, {})


if __name__ == "__main__":
    unittest.main(verbosity=2)

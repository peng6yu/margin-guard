#!/usr/bin/env python3
"""L1 抽取层的单元测试。

不依赖 pytest，用标准库 unittest，直接跑：
    python3 -I tests/test_extract.py
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.extract.project import build_project  # noqa: E402
from src.extract.records import (  # noqa: E402
    DELETED,
    RecordFormatError,
    parse_file,
    split_line,
)


def rec(shell: dict, body: dict) -> str:
    """按官方格式拼一行记录：{shell}||{body}|"""
    return f"{json.dumps(shell)}||{json.dumps(body)}|"


class TestSplitLine(unittest.TestCase):
    def test_basic(self):
        line = rec({"type": "NET", "ticket": 1, "id": "abc"}, {"foo": 1})
        shell, body = split_line(line)
        self.assertEqual(shell["type"], "NET")
        self.assertEqual(body["foo"], 1)

    def test_last_line_without_trailing_pipe(self):
        """真机最后一行的记录不带结尾 '|'（lceda-pro 4.1.123 实测）。"""
        line = f'{json.dumps({"type": "NET", "ticket": 1, "id": "a"})}||{json.dumps({"foo": 1})}'
        shell, body = split_line(line)
        self.assertEqual(shell["type"], "NET")
        self.assertEqual(body["foo"], 1)

    def test_deletion_marker_empty_body(self):
        """body 为空（`|||`）是删除标记，不是坏行。"""
        shell, body = split_line('{"type":"ATTR","ticket":34,"id":"e536"}|||')
        self.assertEqual(shell["id"], "e536")
        self.assertIs(body, DELETED)

    def test_deletion_marker_json_empty_string(self):
        """body 为 `""` 也是删除标记（官方格式文档的写法）。"""
        shell, body = split_line('{"type":"ATTR","ticket":34,"id":"e536"}||""|')
        self.assertIs(body, DELETED)

    def test_body_containing_double_pipe_inside_string(self):
        # JSON 字符串里含 "||" 也不能误切：我们按最后一次 split 的位置判断
        body = {"note": "a||b"}
        line = f'{json.dumps({"type": "X"}, ensure_ascii=False)}||{json.dumps(body, ensure_ascii=False)}|'
        shell, got = split_line(line)
        self.assertEqual(got["note"], "a||b")

    def test_wrong_separator_count(self):
        with self.assertRaises(RecordFormatError):
            split_line('{"type":"X"}||{}||{}|')

    def test_invalid_json(self):
        with self.assertRaises(RecordFormatError):
            split_line('{not json}||{}|')

    def test_crlf_tolerated(self):
        line = rec({"type": "X", "ticket": 0, "id": "a"}, {}) + "\r\n"
        shell, _ = split_line(line)
        self.assertEqual(shell["type"], "X")

    def test_empty_line_rejected(self):
        with self.assertRaises(RecordFormatError):
            split_line("")


class TestParseFile(unittest.TestCase):
    def test_dochead_splits_documents(self):
        text = "".join([
            rec({"type": "DOCHEAD", "ticket": 1, "id": "u1",
                 "docType": "SYMBOL", "uuid": "u1"}, {}) + "\n",
            rec({"type": "PART", "ticket": 2, "id": "p1"},
                {"partId": "R.1"}) + "\n",
            rec({"type": "DOCHEAD", "ticket": 3, "id": "u2",
                 "docType": "SCH_PAGE", "uuid": "u2"}, {}) + "\n",
            rec({"type": "COMPONENT", "ticket": 4, "id": "c1"},
                {"partId": "R.1"}) + "\n",
        ])
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "P1.esch2"
            p.write_text(text, encoding="utf-8")
            sf = parse_file(p)
        self.assertEqual(sf.doc_types, ["SYMBOL", "SCH_PAGE"])
        self.assertEqual(len(sf.documents[0].records), 1)
        self.assertEqual(sf.documents[0].records[0].type, "PART")
        self.assertEqual(len(sf.documents[1].records), 1)

    def test_dochead_hook_is_consumed_not_stored_as_record(self):
        text = rec({"type": "DOCHEAD", "ticket": 1, "id": "u",
                    "docType": "PCB", "uuid": "u"}, {}) + "\n"
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "b.epcb2"
            p.write_text(text, encoding="utf-8")
            sf = parse_file(p)
        self.assertEqual(len(sf.documents), 1)
        self.assertEqual(sf.documents[0].records, [])

    def test_orphan_records_before_any_dochead(self):
        text = rec({"type": "META", "ticket": 1, "id": "m"}, {"t": 1}) + "\n"
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.esch2"
            p.write_text(text, encoding="utf-8")
            sf = parse_file(p)
        self.assertEqual(len(sf.orphans), 1)
        self.assertEqual(sf.orphans[0].type, "META")

    def test_strict_raises_on_bad_line(self):
        text = "garbage\n"
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.esch2"
            p.write_text(text, encoding="utf-8")
            with self.assertRaises(RecordFormatError):
                parse_file(p, strict=True)

    def test_lenient_skips_bad_line(self):
        text = "garbage\n" + rec({"type": "DOCHEAD", "ticket": 2, "id": "u",
                                 "docType": "SCH_PAGE", "uuid": "u"}, {}) + "\n"
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.esch2"
            p.write_text(text, encoding="utf-8")
            sf = parse_file(p, strict=False)
        self.assertEqual(sf.doc_types, ["SCH_PAGE"])

    def test_dochead_missing_doc_type_does_not_crash(self):
        text = rec({"type": "DOCHEAD", "ticket": 1, "id": "u"}, {"uuid": "u"}) + "\n"
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.esch2"
            p.write_text(text, encoding="utf-8")
            sf = parse_file(p)
        self.assertEqual(len(sf.documents), 1)
        self.assertEqual(sf.documents[0].uuid, "u")

    def test_real_machine_file_accepted(self):
        """真机文件形态：DOCHEAD 无 id、字段全在 body、末行无 '|'、含删除行。

        每一条都取自 lceda-pro 4.1.123 实际写出的 P1.esch2，
        见 接力报告.md 第 2.2 / 2.3 节。
        """
        lines = [
            '{"type":"DOCHEAD","ticket":6}||{"docType":"SYMBOL","client":"65eafe18da58bcb4",'
            '"uuid":"fa9503ea7861c20e","updateTime":1796364891669,"editVersion":"4.1.123","user":{}}|',
            '{"type":"PART","ticket":2,"id":"pid8a0e77bacb214e"}||{"BBOX":[459.5,190.5,1160.5,7],"title":""}|',
            '{"type":"ATTR","ticket":57,"id":"e8"}||{"key":"Symbol","value":"fa9503ea7861c20e",'
            '"parentId":"pid8a0e77bacb214e","partId":"pid8a0e77bacb214e"}|',
            '{"type":"ATTR","ticket":34,"id":"e536"}|||',
            '{"type":"DOCHEAD","ticket":3}||{"docType":"SCH_PAGE","client":"65eafe18da58bcb4",'
            '"uuid":"1f517b21e8bc9545","editVersion":"4.1.123","user":{}}|',
            '{"type":"COMPONENT","ticket":61,"id":"b8c9d538382091ee"}||{"partId":"pid8a0e77bacb214e",'
            '"x":0,"y":0,"rotation":0,"isMirror":false,"attrs":{"Footprints":"[]","Devices":"[]",'
            '"DeviceName":"{\\"name\\":\\"Drawing-Symbol_A4\\",\\"uuid\\":\\"3f73\\",\\"source\\":\\"\\"}",'
            '"FootprintName":null},"zIndex":null,"yAxisDirection":"up"}',   # 末行：无结尾 '|'
        ]
        text = "\n".join(lines)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "P1.esch2"
            p.write_text(text, encoding="utf-8")
            sf = parse_file(p, strict=True)   # 严格模式也不该炸

        self.assertEqual(sf.doc_types, ["SYMBOL", "SCH_PAGE"])
        self.assertEqual(sf.documents[0].uuid, "fa9503ea7861c20e")
        self.assertEqual(sf.documents[1].uuid, "1f517b21e8bc9545")
        # 删除行保留在原始流里，但不出现在 live 流里
        self.assertEqual(sum(1 for r in sf.documents[0].records if r.deleted), 1)
        live_types = [r.type for r in sf.documents[0].live_records()]
        self.assertEqual(live_types, ["PART", "ATTR"])

    def test_deletion_supersedes_older_same_id(self):
        """同 type+id：大 ticket 的删除标记让旧记录作废。"""
        text = (
            rec({"type": "DOCHEAD", "ticket": 0}, {"docType": "SCH_PAGE", "uuid": "u"}) + "\n"
            + rec({"type": "ATTR", "ticket": 5, "id": "a1"}, {"key": "Value", "value": "10k"}) + "\n"
            + '{"type":"ATTR","ticket":9,"id":"a1"}|||\n'
        )
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.esch2"
            p.write_text(text, encoding="utf-8")
            sf = parse_file(p)
        self.assertEqual([r.type for r in sf.documents[0].live_records()], [])

    def test_deletion_with_smaller_ticket_is_ignored(self):
        """旧 ticket 的删除标记不应抹掉新记录。"""
        text = (
            rec({"type": "DOCHEAD", "ticket": 0}, {"docType": "SCH_PAGE", "uuid": "u"}) + "\n"
            + '{"type":"ATTR","ticket":3,"id":"a1"}|||\n'
            + rec({"type": "ATTR", "ticket": 9, "id": "a1"}, {"key": "Value", "value": "10k"}) + "\n"
        )
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.esch2"
            p.write_text(text, encoding="utf-8")
            sf = parse_file(p)
        live = list(sf.documents[0].live_records())
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0].get("value"), "10k")


class TestRecordGet(unittest.TestCase):
    def test_nested_get(self):
        text = rec({"type": "DOCHEAD", "ticket": 1, "id": "u",
                    "docType": "SCH_PAGE", "uuid": "u"}, {}) + "\n" + \
               rec({"type": "COMPONENT", "ticket": 2, "id": "c"},
                   {"a": {"b": 7}}) + "\n"
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.esch2"
            p.write_text(text, encoding="utf-8")
            sf = parse_file(p)
        r = sf.documents[0].records[0]
        self.assertEqual(r.get("a", "b"), 7)
        self.assertIsNone(r.get("a", "missing"))
        self.assertEqual(r.get("x", "y", default="—"), "—")

    def test_get_on_non_dict_returns_default(self):
        text = rec({"type": "DOCHEAD", "ticket": 1, "id": "u",
                    "docType": "P", "uuid": "u"}, {}) + "\n" + \
               rec({"type": "COMPONENT", "ticket": 2, "id": "c"},
                   {"scalar": 5}) + "\n"
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.esch2"
            p.write_text(text, encoding="utf-8")
            sf = parse_file(p)
        r = sf.documents[0].records[0]
        self.assertEqual(r.get("scalar", "deeper", default="n/a"), "n/a")


class TestBuildProject(unittest.TestCase):
    def _make(self, d: Path, designators=("R1", "R2")) -> None:
        sch = d / "sch" / "Schematic1"
        sch.mkdir(parents=True)
        lines = [rec({"type": "DOCHEAD", "ticket": 0, "id": "pg",
                      "docType": "SCH_PAGE", "uuid": "pg"}, {}) + "\n"]
        tk = 1
        for i, des in enumerate(designators):
            cid = f"{i:016x}"
            lines.append(rec({"type": "COMPONENT", "ticket": tk, "id": cid},
                             {"partId": f"{des}.1", "x": i}) + "\n")
            tk += 1
            for key, val in [("Designator", des), ("Value", "10k"),
                             ("Supplier Part", f"C{i:05d}")]:
                lines.append(rec({"type": "ATTR", "ticket": tk,
                                  "id": f"a{tk:015x}"},
                                 {"parentId": cid, "key": key,
                                  "value": val}) + "\n")
                tk += 1
        (sch / "P1.esch2").write_text("".join(lines), encoding="utf-8")

    def test_components_extracted(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "Board"
            self._make(root)
            p = build_project(root)
        self.assertEqual(sorted(p.components), ["R1", "R2"])
        self.assertEqual(p.components["R1"].attributes["Value"], "10k")
        self.assertEqual(p.components["R1"].attributes["Supplier Part"], "C00000")

    def test_missing_dir_raises(self):
        with self.assertRaises(NotADirectoryError):
            build_project("/nonexistent/path/xyz")

    def test_empty_dir_reports_diagnostic(self):
        with tempfile.TemporaryDirectory() as d:
            p = build_project(d)
        self.assertEqual(p.component_count, 0)
        self.assertTrue(any(".eprj3" in x for x in p.diagnostics))

    def test_duplicate_designator_flagged_not_crash(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "Board"
            self._make(root, designators=("R1", "R1"))
            p = build_project(root)
        self.assertEqual(p.component_count, 2)
        self.assertTrue(any("位号重复" in x for x in p.diagnostics))

    def test_no_components_reports_diagnostic(self):
        """没有 COMPONENT 记录时必须明确报告，而不是静默返回空。"""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "Board"
            sch = root / "sch" / "S1"
            sch.mkdir(parents=True)
            (sch / "P1.esch2").write_text(
                rec({"type": "DOCHEAD", "ticket": 0, "id": "p",
                     "docType": "SCH_PAGE", "uuid": "p"}, {}) + "\n",
                encoding="utf-8")
            p = build_project(root)
        self.assertEqual(p.component_count, 0)
        self.assertTrue(any("COMPONENT" in x for x in p.diagnostics))

    def test_pcb_file_does_not_contribute_schematic_components(self):
        """PCB 里的 COMPONENT 不应被当成原理图器件重复计数。"""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "Board"
            self._make(root)
            pcb = root / "pcb"
            pcb.mkdir(parents=True)
            (pcb / "B.epcb2").write_text(
                rec({"type": "DOCHEAD", "ticket": 0, "id": "b",
                     "docType": "PCB", "uuid": "b"}, {}) + "\n" +
                rec({"type": "COMPONENT", "ticket": 1, "id": "x" * 16},
                    {"x": 1}) + "\n",
                encoding="utf-8")
            p = build_project(root)
        self.assertEqual(p.component_count, 2)

    def test_same_page_filename_in_two_schematics(self):
        """真机里 sch/S1/P1.esch2 与 sch/S2/P1.esch2 并存，必须分别抽取。"""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "Board"
            for sch, des in (("S1", "R1"), ("S2", "R2")):
                sub = root / "sch" / sch
                sub.mkdir(parents=True)
                cid = f"{des.lower()}" * 8
                (sub / "P1.esch2").write_text(
                    rec({"type": "DOCHEAD", "ticket": 0},
                        {"docType": "SCH_PAGE", "uuid": f"u{sch}"}) + "\n"
                    + rec({"type": "COMPONENT", "ticket": 1, "id": cid},
                          {"partId": "p", "attrs": {}}) + "\n"
                    + rec({"type": "ATTR", "ticket": 2, "id": f"a{des}"},
                          {"parentId": cid, "key": "Designator", "value": des}) + "\n",
                    encoding="utf-8")
            p = build_project(root)
        self.assertEqual(sorted(p.components), ["R1", "R2"])
        origins = {c.origin for c in p.components.values()}
        self.assertEqual(len(origins), 2)          # 出处能区分到目录
        self.assertFalse(any("位号重复" in x for x in p.diagnostics))

    def test_attr_on_part_row_is_used_for_symbol_doc(self):
        """符号页 ATTR 的 parentId 指向 PART 行的 id，不是 COMPONENT。"""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "Board"
            sub = root / "sch" / "S1"
            sub.mkdir(parents=True)
            (sub / "P1.esch2").write_text(
                rec({"type": "DOCHEAD", "ticket": 0},
                    {"docType": "SYMBOL", "uuid": "sym1"}) + "\n"
                + rec({"type": "PART", "ticket": 1, "id": "pid8a0e77bacb214e"},
                      {"title": ""}) + "\n"
                + rec({"type": "COMPONENT", "ticket": 2, "id": "c0ffee"},
                      {"partId": "pid8a0e77bacb214e", "attrs": {}}) + "\n"
                + rec({"type": "ATTR", "ticket": 3, "id": "a1"},
                      {"parentId": "pid8a0e77bacb214e",
                       "key": "Designator", "value": "U9"}) + "\n",
                encoding="utf-8")
            p = build_project(root)
        self.assertIn("U9", p.components)
        self.assertEqual(p.components["U9"].attributes["Designator"], "U9")

    def test_attrs_device_name_is_json_string(self):
        """COMPONENT.attrs.DeviceName 是逐键 JSON 字符串，要解包出 name。"""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "Board"
            sub = root / "sch" / "S1"
            sub.mkdir(parents=True)
            (sub / "P1.esch2").write_text(
                rec({"type": "DOCHEAD", "ticket": 0},
                    {"docType": "SCH_PAGE", "uuid": "pg"}) + "\n"
                + rec({"type": "COMPONENT", "ticket": 1, "id": "c1"}, {
                    "partId": "p",
                    "attrs": {
                        "Devices": "[]", "Footprints": "[]",
                        "DeviceName": json.dumps({"name": "NE555DR", "uuid": "x", "source": ""}),
                        "FootprintName": None,
                    }}) + "\n",
                encoding="utf-8")
            p = build_project(root)
        comp = next(iter(p.components.values()))
        self.assertEqual(comp.attributes["DeviceName"], "NE555DR")
        # 不能把整段 JSON 字符串原样塞进属性里
        self.assertNotIn("{", comp.attributes["DeviceName"])

    def test_comment_is_not_treated_as_value(self):
        """`Comment` 是别的 EDA 的键名，真机没有；不能拿来冒充 Value。"""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "Board"
            sub = root / "sch" / "S1"
            sub.mkdir(parents=True)
            (sub / "P1.esch2").write_text(
                rec({"type": "DOCHEAD", "ticket": 0},
                    {"docType": "SCH_PAGE", "uuid": "pg"}) + "\n"
                + rec({"type": "COMPONENT", "ticket": 1, "id": "c1"},
                      {"partId": "p", "attrs": {}}) + "\n"
                + rec({"type": "ATTR", "ticket": 2, "id": "a1"},
                      {"parentId": "c1", "key": "Designator", "value": "R1"}) + "\n"
                + rec({"type": "ATTR", "ticket": 3, "id": "a2"},
                      {"parentId": "c1", "key": "Comment", "value": "10k"}) + "\n",
                encoding="utf-8")
            p = build_project(root)
        self.assertNotIn("Value", p.components["R1"].attributes)

    def test_deleted_attr_is_not_applied(self):
        """被删除标记覆盖的 ATTR 不应进入器件属性。"""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "Board"
            sub = root / "sch" / "S1"
            sub.mkdir(parents=True)
            (sub / "P1.esch2").write_text(
                rec({"type": "DOCHEAD", "ticket": 0},
                    {"docType": "SCH_PAGE", "uuid": "pg"}) + "\n"
                + rec({"type": "COMPONENT", "ticket": 1, "id": "c1"},
                      {"partId": "p", "attrs": {}}) + "\n"
                + rec({"type": "ATTR", "ticket": 2, "id": "a1"},
                      {"parentId": "c1", "key": "Designator", "value": "R1"}) + "\n"
                + rec({"type": "ATTR", "ticket": 3, "id": "a2"},
                      {"parentId": "c1", "key": "Value", "value": "10k"}) + "\n"
                + '{"type":"ATTR","ticket":9,"id":"a2"}|||\n',
                encoding="utf-8")
            p = build_project(root)
        self.assertIn("R1", p.components)
        self.assertNotIn("Value", p.components["R1"].attributes)


class TestUnvaluedAttrs(unittest.TestCase):
    """真机把库属性的值留空（value:null），必须显式暴露而不是静默丢掉。"""

    def test_null_value_recorded_as_unvalued(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "Board"
            sub = root / "sch" / "S1"
            sub.mkdir(parents=True)
            (sub / "P1.esch2").write_text(
                rec({"type": "DOCHEAD", "ticket": 0},
                    {"docType": "SCH_PAGE", "uuid": "pg"}) + "\n"
                + rec({"type": "COMPONENT", "ticket": 1, "id": "c1"},
                      {"partId": "p", "attrs": {}}) + "\n"
                + rec({"type": "ATTR", "ticket": 2, "id": "a1"},
                      {"parentId": "c1", "key": "Designator", "value": "U1"}) + "\n"
                + rec({"type": "ATTR", "ticket": 2, "id": "a2"},
                      {"parentId": "c1", "key": "Supplier Part", "value": None}) + "\n",
                encoding="utf-8")
            p = build_project(root)
        comp = p.components["U1"]
        self.assertNotIn("Supplier Part", comp.attributes)   # 不能伪造成空串
        self.assertIn("Supplier Part", comp.unvalued_keys)
        self.assertTrue(any("值为 null" in x for x in p.diagnostics))


class TestDeviceLibrary(unittest.TestCase):
    """库属性的真值在 DEVICE 段的 META.attributes 里，不在 SCH_PAGE。"""

    def _build(self, d: Path, device_uuid: str, lib_attrs: dict | None):
        root = Path(d) / "Board"
        sub = root / "sch" / "S1"
        sub.mkdir(parents=True)
        lines = [
            rec({"type": "DOCHEAD", "ticket": 0}, {"docType": "SCH_PAGE", "uuid": "pg"}),
            rec({"type": "COMPONENT", "ticket": 1, "id": "c1"}, {"partId": "p", "attrs": {}}),
            rec({"type": "ATTR", "ticket": 2, "id": "a1"},
                {"parentId": "c1", "key": "Designator", "value": "U1"}),
            rec({"type": "ATTR", "ticket": 2, "id": "a2"},
                {"parentId": "c1", "key": "Device", "value": device_uuid}),
            rec({"type": "ATTR", "ticket": 2, "id": "a3"},
                {"parentId": "c1", "key": "Supplier Part", "value": None}),
        ]
        if lib_attrs is not None:
            lines.append(rec({"type": "DOCHEAD", "ticket": 5},
                              {"docType": "DEVICE", "uuid": device_uuid}))
            lines.append(rec({"type": "META", "ticket": 5, "id": "META"},
                             {"title": "NE555DR_C7593", "attributes": lib_attrs}))
        (sub / "P1.esch2").write_text(
            "\n".join(lines) + "\n", encoding="utf-8")
        return build_project(root)

    def test_library_attrs_fill_missing_values(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._build(d, "dev1", {
                "Supplier Part": "C7593",
                "Manufacturer Part": "NE555DR",
                "Value": "10kΩ",
            })
        comp = p.components["U1"]
        self.assertEqual(comp.attributes["Supplier Part"], "C7593")
        self.assertEqual(comp.device_uuid, "dev1")
        self.assertNotIn("Supplier Part", comp.unvalued_keys)

    def test_no_device_doc_leaves_key_unvalued(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._build(d, "dev1", None)
        comp = p.components["U1"]
        self.assertIn("Supplier Part", comp.unvalued_keys)

    def test_device_doc_does_not_create_components(self):
        """DEVICE 段不能被当成器件实例重复计数。"""
        with tempfile.TemporaryDirectory() as d:
            p = self._build(d, "dev1", {"Supplier Part": "C7593"})
        self.assertEqual(p.component_count, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)

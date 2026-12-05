"""价格客户端的单元测试：阶梯价、起订量、降级、过期。

不访问网络——所有测试用固定快照或本地桩。
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from data.price_client import PriceClient, PriceTier, Quote  # noqa: E402


def make_quote(code="C1", tiers=None, stock=100):
    return Quote(
        code=code, model="TEST", package="0603", stock=stock,
        tiers=tuple([PriceTier(5, 49, 1.0), PriceTier(50, None, 0.5)] if tiers is None else tiers),
        source="live", as_of="2026-12-05",
    )


def write_snapshot(parts, stamp="2026-12-05"):
    f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    json.dump({"fetched_at": stamp, "currency": "CNY", "parts": parts}, f)
    f.close()
    return f.name


class TestTierSelection(unittest.TestCase):
    def test_first_tier(self):
        q = make_quote()
        self.assertEqual(q.unit_price(10), 1.0)

    def test_second_tier(self):
        q = make_quote()
        self.assertEqual(q.unit_price(50), 0.5)

    def test_below_moq_uses_first_tier(self):
        """低于起订量不该返回 None，应按第一档价算——否则会低估成本。"""
        q = make_quote()
        self.assertEqual(q.unit_price(1), 1.0)

    def test_above_last_tier(self):
        q = make_quote()
        self.assertEqual(q.unit_price(9999), 0.5)

    def test_no_tiers(self):
        q = make_quote(tiers=[])
        self.assertIsNone(q.unit_price(10))

    def test_payable_bumps_to_moq(self):
        q = make_quote()
        self.assertEqual(q.payable(2), (5, 1.0))
        self.assertEqual(q.payable(60), (60, 0.5))


class TestBomTotal(unittest.TestCase):
    def setUp(self):
        self.parts = {
            "C1": {"code": "C1", "model": "A", "package": "0603", "stock": 100,
                   "ladder": [{"from": 5, "to": None, "cny": 1.0}],
                   "snapshot_date": "2026-12-05"},
        }
        self.snap = write_snapshot(self.parts)

    def tearDown(self):
        Path(self.snap).unlink(missing_ok=True)

    def test_moq_inflates_cost(self):
        """要 2 颗、起订 5 颗，成本应按 5 颗算。"""
        pc = PriceClient(snapshot=self.snap)
        # 用快照路径（接口地址置空避免联网）
        import data.price_client as m
        old = m.API
        m.API = "https://127.0.0.1:1/x"
        try:
            r = pc.bom_total({"C1": 2})
        finally:
            m.API = old
        self.assertTrue(r["determined"])
        self.assertEqual(r["lines"][0]["buy"], 5)
        self.assertAlmostEqual(r["total_cny"], 5.0)

    def test_unknown_part_makes_total_undetermined(self):
        pc = PriceClient(snapshot=self.snap)
        import data.price_client as m
        old = m.API
        m.API = "https://127.0.0.1:1/x"
        try:
            r = pc.bom_total({"C1": 1, "NOPE": 1})
        finally:
            m.API = old
        self.assertIsNone(r["total_cny"])
        self.assertFalse(r["determined"])
        self.assertIn("NOPE", r["unpriced"])


class TestFallback(unittest.TestCase):
    def setUp(self):
        import data.price_client as m
        self.m = m
        self._old = m.API
        m.API = "https://127.0.0.1:1/unreachable"

    def tearDown(self):
        self.m.API = self._old

    def test_falls_back_to_snapshot(self):
        snap = write_snapshot({"C1": {
            "code": "C1", "model": "A", "package": "0603", "stock": 5,
            "ladder": [{"from": 1, "to": None, "cny": 2.0}],
            "snapshot_date": "2026-12-05"}})
        try:
            r = PriceClient(snapshot=snap).query(["C1"])
            self.assertEqual(r.source, "snapshot")
            self.assertIn("C1", r.quotes)
            self.assertTrue(any("降级" in d for d in r.diagnostics))
        finally:
            Path(snap).unlink(missing_ok=True)

    def test_expired_snapshot_is_undetermined(self):
        snap = write_snapshot({"C1": {
            "code": "C1", "model": "A", "package": "0603", "stock": 5,
            "ladder": [{"from": 1, "to": None, "cny": 2.0}],
            "snapshot_date": "2020-01-01"}}, stamp="2020-01-01")
        try:
            r = PriceClient(snapshot=snap, max_age_days=90).query(["C1"])
            self.assertEqual(r.source, "none")
            self.assertFalse(r.determined())
            self.assertTrue(any("过期" in d for d in r.diagnostics))
        finally:
            Path(snap).unlink(missing_ok=True)

    def test_no_snapshot_at_all(self):
        r = PriceClient(snapshot="/nonexistent/x.json").query(["C1"])
        self.assertEqual(r.source, "none")
        self.assertFalse(r.determined())

    def test_foreign_snapshot_format_is_undetermined(self):
        """美元快照的 parts 是列表，不是本客户端写的字典形态。

        降级层遇到读不懂的快照必须报 UNDETERMINED，而不是抛 AttributeError。
        "最差也能如实说算不了"是这套三层设计的前提。
        """
        raw = {"fetched_at": "2026-12-05", "parts": [
            {"product_code": "C1", "price_ladder": [{"qty": 1, "usd": 0.5}]}]}
        tmp = tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8")
        try:
            json.dump(raw, tmp)
            tmp.close()
            r = PriceClient(snapshot=tmp.name).query(["C1"])
            self.assertEqual(r.source, "none")
            self.assertFalse(r.determined())
        finally:
            Path(tmp.name).unlink(missing_ok=True)


class TestSnapshotRoundTrip(unittest.TestCase):
    def test_write_then_read(self):
        import data.price_client as m
        old = m.API
        m.API = "https://127.0.0.1:1/x"
        out = tempfile.NamedTemporaryFile(suffix=".json", delete=False).name
        try:
            pc = PriceClient(snapshot=out)
            q = make_quote(code="C9")
            pc._write_snapshot({"C9": q})          # 直接测写
            back, stamp = pc._read_snapshot()
            self.assertIn("C9", back)
            self.assertEqual(back["C9"].price_at_1, 1.0)
            self.assertTrue(stamp)
        finally:
            m.API = old
            Path(out).unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)

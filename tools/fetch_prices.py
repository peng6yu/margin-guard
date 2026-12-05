#!/usr/bin/env python3
"""验证立创商城价格/库存数据源可用性，并把结果写成快照。

用法:
    python3 -I tools/fetch_prices.py                      # 验证并打印
    python3 -I tools/fetch_prices.py --write              # 写入 data/prices/usd-latest.json

数据源: https://wmsc.lcsc.com/ftps/wm/product/detail?productCode=<C编号>
2026-12-05 验证：8/8 器件命中，含价格阶梯、库存、封装、分类参数。

重要限制: 该接口返回 **美元** 价格（currencyType=USD）。
目标是人民币预算，所以必须换算，换算汇率必须**显式记录并带日期**，
不允许模型或脚本猜。默认取 data/fx.json 里的人工确认汇率。
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRICES = ROOT / "data" / "prices" / "usd-latest.json"
FX = ROOT / "data" / "fx.json"

API = "https://wmsc.lcsc.com/ftps/wm/product/detail"
UA = "MarginGuard/0.1 (board-cost-verification)"


def load_fx() -> dict:
    if not FX.exists():
        return {"usd_cny": None, "as_of": None, "source": None}
    return json.loads(FX.read_text(encoding="utf-8"))


def probe(product_code: str, timeout: int = 20) -> dict:
    url = f"{API}?{urllib.parse.urlencode({'productCode': product_code})}"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, json.JSONDecodeError, TimeoutError) as exc:
        return {"product_code": product_code, "ok": False, "error": str(exc)}

    if payload.get("code") != 200 or not payload.get("result"):
        return {
            "product_code": product_code,
            "ok": False,
            "error": f"api code={payload.get('code')} msg={payload.get('msg')}",
        }

    r = payload["result"]
    ladder = [
        {"qty": row.get("ladder"), "usd": float(row["productPrice"])}
        for row in (r.get("productPriceList") or [])
        if row.get("productPrice") is not None
    ]
    stock = r.get("domesticStockVO") or {}
    return {
        "product_code": product_code,
        "ok": True,
        "model": r.get("productModel"),
        "package": r.get("encapStandard"),
        "category": ", ".join(
            c.get("catalogNameEn", "") for c in (r.get("parentCatalogList") or [])
        ),
        "stock": {
            "total": stock.get("total", r.get("stockNumber")),
            "ship_immediately": stock.get("shipImmediately"),
        },
        "currency": r.get("currencyType"),
        "price_ladder": ladder,
        "min_buy": r.get("minBuyNumber"),
        "datasheet": r.get("pdfUrl"),
    }


def cny_at(ladder: list[dict], qty: int, rate: float | None) -> dict | None:
    """在给定采购量下取对应阶梯价并换算人民币。"""
    if not ladder:
        return None
    chosen = ladder[0]
    for row in ladder:
        if qty >= row["qty"]:
            chosen = row
    if rate is None:
        return {"qty": chosen["qty"], "usd": chosen["usd"], "cny": None,
                "note": "缺 USD→CNY 汇率，不能出人民币价"}
    return {
        "qty": chosen["qty"],
        "usd": chosen["usd"],
        "cny": round(chosen["usd"] * rate, 4),
        "rate": rate,
    }


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("codes", nargs="*", help="立创编号；省略则读 data/parts/*.json")
    ap.add_argument("--qty", type=int, default=10, help="采购量，用于选阶梯价")
    ap.add_argument("--write", action="store_true", help="写入 data/prices/usd-latest.json")
    args = ap.parse_args(argv)

    if args.codes:
        codes = args.codes
    else:
        codes = sorted(p.stem for p in (ROOT / "data" / "parts").glob("*.json"))

    fx = load_fx()
    rate = fx.get("usd_cny")
    print(f"== 验证价格数据源 ==  {datetime.now(timezone.utc).isoformat(timespec='seconds')}")
    print(f"汇率来源: {fx.get('source') or '未配置'}  1 USD = {rate} CNY (as_of {fx.get('as_of')})")
    print()

    results, ok_count = [], 0
    for code in codes:
        r = probe(code)
        results.append(r)
        if not r["ok"]:
            print(f"  {code:<10} ✗ {r['error']}")
            continue
        ok_count += 1
        p = cny_at(r["price_ladder"], args.qty, rate)
        price_cny = f"{p['cny']:.4f} CNY" if p and p["cny"] is not None else f"{p['usd']} USD (未换算)"
        print(f"  {code:<10} ✓ {r['model']:<22} {r['package']:<10} "
              f"库存 {r['stock']['total']:>9}  @{args.qty}只 {price_cny}")

    print()
    print(f"命中 {ok_count}/{len(codes)}")
    if rate is None:
        print("⚠ 无人民币汇率：只能给美元价或人工快照，不能算人民币预算")

    if args.write:
        PRICES.parent.mkdir(parents=True, exist_ok=True)
        PRICES.write_text(
            json.dumps(
                {"fetched_at": date.today().isoformat(), "currency": "USD",
                 "source": API, "fx": fx, "parts": results},
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"已写入 {PRICES.relative_to(ROOT)}")

    return 0 if ok_count == len(codes) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

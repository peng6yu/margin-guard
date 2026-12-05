#!/usr/bin/env python3
"""从嘉立创官方接口拉取人民币价格与库存（无需登录、无需 token）。

## 接口

    POST https://pro.lceda.cn/api/eda/product/search
    Content-Type: application/json
    Body: {"codes": "C6186,C7593"}      ← 逗号分隔的立创编号

返回 ``result.productList[]``，每项含：

    code             立创编号
    model            型号
    standard         封装
    stockNumber      库存
    priceList[]      价格阶梯：{startNumber, endNumber, price}  ← price 是人民币
    pdfFileUrl       datasheet 链接
    productParams    参数表

**关键：不需要任何认证头、不需要登录。** 2026-12-05 实测，
`curl` 与 `python urllib` 裸请求即可返回完整数据，8/8 命中。

## 怎么找到的

路径藏在客户端 bundle 的 `A.apis.eda.productSearch` 里。
之前一直以为要打 `client.lceda.cn`（那是页面 origin），实际接口在
**`pro.lceda.cn`**，且必须是页面/客户端上下文才认得这个相对路径。

## 与美元接口的关系

`wmsc.lcsc.com` 给美元（国际站），这个给人民币（国内站）。**本项目用这个**，
因为预算是人民币，且它是官方接口、无鉴权、稳定。

美元接口仍保留作为交叉校验：两边的定价体系独立，比价能发现异常。
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "data" / "prices" / "cny-latest.json"

API = "https://pro.lceda.cn/api/eda/product/search"

# 必须用自定义 UA。**不要改成浏览器的 "Mozilla/5.0" 或默认的 "Python-urllib"**
# ——实测这两个会被前置 WAF 返回 HTTP 418（不是鉴权失败，是 UA 过滤）。
# 自定义 UA 反而放行。这条反直觉，但实测如此，改之前先读这里。
UA = "MarginGuard/0.1 (component-cost)"

# 接口实测上限：一次请求返回的条数最多约 8-9 条，
# 且**不存在的编号也占位**（请求 10 个不存在的，只返回 8 条）。
# 所以必须按 8 个一组分块，不能指望一次拉完。
# 带不带服务端发的匿名 session cookie 都不改变这个上限。
CHUNK = 8


def fetch(codes: list[str], timeout: int = 25) -> dict:
    """按 CHUNK 大小分块拉取，合并结果。

    分块是必需的：接口对单次请求的返回条数有硬上限，超出的编号会被丢弃
    而不会报错。这个上限实测在 8~9 之间，取 8 保守。
    """
    merged: list[dict] = []
    total = 0
    for i in range(0, len(codes), CHUNK):
        chunk = codes[i:i + CHUNK]
        body = json.dumps({"codes": ",".join(chunk)}).encode("utf-8")
        req = urllib.request.Request(
            API,
            data=body,
            headers={"Content-Type": "application/json", "User-Agent": UA},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        if payload.get("code") != 200:
            raise RuntimeError(
                f"接口返回 code={payload.get('code')} msg={payload.get('msg')}"
            )
        result = payload["result"]
        merged.extend(result.get("productList") or [])
        total += result.get("total") or 0

    return {"productList": merged, "total": len(merged)}


def normalize(product: dict) -> dict:
    """把接口字段整理成项目内部格式，保留原始时间戳与来源。"""
    ladder = []
    for tier in product.get("priceList") or []:
        end = tier.get("endNumber")
        # 接口用 -5 表示"最后一档无上限"
        ladder.append({
            "from": tier.get("startNumber"),
            "to": None if end is None or end < 0 else end,
            "cny": float(tier["price"]),
        })
    return {
        "code": product.get("code"),
        "model": product.get("model"),
        "package": product.get("standard"),
        "stock": product.get("stockNumber"),
        "ladder": ladder,
        "datasheet": product.get("pdfFileUrl"),
        "category": product.get("catalogName"),
        "onsale": product.get("onsale"),
        "has_stock": product.get("hasStock"),
    }


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("codes", nargs="*", help="立创编号；省略则读 data/parts/*.json")
    ap.add_argument("--write", action="store_true", help="写入 data/prices/cny-latest.json")
    args = ap.parse_args(argv)

    if args.codes:
        codes = args.codes
    else:
        codes = sorted(p.stem for p in (ROOT / "data" / "parts").glob("*.json"))
    if not codes:
        print("没有可查询的器件", file=sys.stderr)
        return 2

    try:
        result = fetch(codes)
    except (urllib.error.URLError, RuntimeError, TimeoutError) as exc:
        print(f"拉取失败: {exc}", file=sys.stderr)
        return 1

    products = result.get("productList") or []
    print(f"== 嘉立创人民币价 ==  {date.today().isoformat()}")
    print(f"请求 {len(codes)} 颗，返回 {len(products)} 颗\n")

    rows = []
    for p in products:
        n = normalize(p)
        rows.append(n)
        first = n["ladder"][0]["cny"] if n["ladder"] else None
        price = f"￥{first}" if first is not None else "无报价"
        print(f"  {n['code']:<10} {str(n['model']):<22} {str(n['package'])[:10]:<12} "
              f"库存 {n['stock']:>9}  {price}")

    found = {r["code"] for r in rows}
    missing = [c for c in codes if c not in found]
    if missing:
        print(f"\n未返回: {', '.join(missing)}")

    if args.write:
        store = {}
        if TARGET.exists():
            store = json.loads(TARGET.read_text(encoding="utf-8")).get("parts", {})
        for r in rows:
            store[r["code"]] = {**r, "snapshot_date": date.today().isoformat(),
                                "source": API}
        TARGET.parent.mkdir(parents=True, exist_ok=True)
        TARGET.write_text(
            json.dumps({"fetched_at": date.today().isoformat(),
                        "currency": "CNY",
                        "source": API,
                        "parts": store}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"\n已写入 {TARGET.relative_to(ROOT)}（累计 {len(store)} 颗）")

    return 0 if not missing else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

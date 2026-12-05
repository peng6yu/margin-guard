"""价格数据的获取、缓存与降级。

## 为什么要有降级

价格来自 `POST pro.lceda.cn/api/eda/product/search`。这个接口是从客户端
bundle 里找到的，**官方文档没有列出、开放平台也不提供**。它现在无鉴权可用，
但这是"没设防"而不是"被授权"，随时可能被加上 token 校验。

所以设计成三层，任一层挂了都不至于让整个成本闸门崩掉：

1. **实时请求** —— 正常路径
2. **本地快照** —— 接口挂了就用上次成功的 `data/prices/cny-latest.json`
3. **判 UNDETERMINED** —— 快照也没有或已过期，如实说"算不了"

**绝不猜价格。** 一层都没有时报 `UNDETERMINED`，让上游决定要不要继续。

## 缓存策略

成功拉到就写回快照，带 `fetched_at`。读快照时检查年龄，
超过 `max_age_days` 判过期——三个月前的价格和没有价格，对成本判定的
可信度是一样的。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

API = "https://pro.lceda.cn/api/eda/product/search"

# 必须自定义 UA。Mozilla/5.0 与 Python-urllib 会被前置 WAF 返回 418，
# 自定义 UA 反而放行（反直觉，但实测如此）。
UA = "MarginGuard/0.1 (component-cost)"

# 单次最多返回约 8 条，且不存在的编号也占位。必须分块。
CHUNK = 8


@dataclass(frozen=True)
class PriceTier:
    start: int
    end: int | None      # None 表示无上限（接口用 -5 表示）
    cny: float


@dataclass(frozen=True)
class Quote:
    """一次报价，含来源与新鲜度。"""

    code: str
    model: str
    package: str
    stock: int | None
    tiers: tuple[PriceTier, ...]
    source: str                 # "live" | "snapshot"
    as_of: str | None           # 日期
    datasheet: str = ""

    @property
    def price_at_1(self) -> float | None:
        """起订量下一颗的单价。"""
        return self.tiers[0].cny if self.tiers else None

    def unit_price(self, qty: int) -> float | None:
        """按采购量取对应档价。

        低于起订量时**取第一档价**，而不是返回 None：买 2 颗器件也得按
        5 颗的起订量下单，忽略这一点会把成本算低。这是最常见的成本低估来源。
        """
        if not self.tiers:
            return None
        if qty < self.tiers[0].start:
            return self.tiers[0].cny
        chosen = self.tiers[0]
        for t in self.tiers:
            if qty >= t.start:
                chosen = t
        return chosen.cny

    def payable(self, qty: int) -> tuple[int, float] | None:
        """实际要付的 (采购数量, 单价)。数量低于起订量时按起订量算。"""
        if not self.tiers:
            return None
        start = self.tiers[0].start
        actual = max(qty, start)
        price = self.unit_price(actual)
        return None if price is None else (actual, price)


@dataclass
class PriceResult:
    quotes: dict[str, Quote] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    source: str = "none"         # 本次整体数据来自哪层
    diagnostics: list[str] = field(default_factory=list)

    def determined(self) -> bool:
        return bool(self.quotes)


def _parse_product(p: dict) -> Quote:
    tiers = []
    for t in p.get("priceList") or []:
        end = t.get("endNumber")
        tiers.append(PriceTier(
            start=int(t.get("startNumber") or 0),
            end=None if end is None or int(end) < 0 else int(end),   # -5 = 无上限
            cny=float(t["price"]),
        ))
    return Quote(
        code=p.get("code", ""),
        model=p.get("model", ""),
        package=p.get("standard", ""),
        stock=int(p["stockNumber"]) if p.get("stockNumber") not in (None, "") else None,
        tiers=tuple(tiers),
        source="live",
        as_of=date.today().isoformat(),
        datasheet=p.get("pdfFileUrl", "") or "",
    )


class PriceClient:
    """价格查询：实时优先，失败降级到快照。"""

    def __init__(self, snapshot: Path | str | None = None,
                 max_age_days: int = 90, timeout: int = 20) -> None:
        self.snapshot = Path(snapshot) if snapshot else None
        self.max_age_days = max_age_days
        self.timeout = timeout

    # ---- 实时 -------------------------------------------------------

    def _fetch_live(self, codes: list[str]) -> PriceResult:
        res = PriceResult(source="live")
        for i in range(0, len(codes), CHUNK):
            chunk = codes[i:i + CHUNK]
            body = json.dumps({"codes": ",".join(chunk)}).encode()
            req = urllib.request.Request(
                API, data=body, method="POST",
                headers={"Content-Type": "application/json", "User-Agent": UA},
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    payload = json.loads(r.read().decode())
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                res.diagnostics.append(f"实时请求失败(块{i//CHUNK}): {exc}")
                res.quotes.clear()
                res.source = "none"
                return res

            if payload.get("code") != 200:
                res.diagnostics.append(f"接口报错: code={payload.get('code')} msg={payload.get('msg')}")
                res.quotes.clear()
                res.source = "none"
                return res

            for p in (payload.get("result") or {}).get("productList") or []:
                q = _parse_product(p)
                if q.code:
                    res.quotes[q.code] = q
        res.missing = [c for c in codes if c not in res.quotes]
        return res

    # ---- 快照 -------------------------------------------------------

    def _read_snapshot(self) -> tuple[dict[str, Quote], str | None]:
        if not self.snapshot or not self.snapshot.exists():
            return {}, None
        try:
            raw = json.loads(self.snapshot.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}, None
        if not isinstance(raw, dict):
            return {}, None
        stamp = raw.get("fetched_at")
        parts = raw.get("parts")
        # 快照可能被换成别的格式（例如美元快照的 parts 是列表）。降级层的
        # 职责是"读不了就如实说读不了"，不是崩溃——所以这里只认本客户端
        # 写出的字典形态，其余一律当无快照。
        if not isinstance(parts, dict):
            return {}, stamp
        out: dict[str, Quote] = {}
        for code, p in parts.items():
            if not isinstance(p, dict):
                continue
            try:
                tiers = tuple(
                    PriceTier(start=int(t["from"]), end=t.get("to"), cny=float(t["cny"]))
                    for t in p.get("ladder") or []
                    if isinstance(t, dict) and "from" in t and "cny" in t
                )
            except (KeyError, TypeError, ValueError):
                continue
            out[str(code)] = Quote(
                code=str(code),
                model=p.get("model", ""),
                package=p.get("package", ""),
                stock=p.get("stock"),
                tiers=tiers,
                source="snapshot",
                as_of=p.get("snapshot_date") or stamp,
                datasheet=p.get("datasheet", ""),
            )
        return out, stamp

    def _snapshot_age_ok(self, stamp: str | None) -> bool:
        if not stamp:
            return False
        try:
            age = (date.today() - date.fromisoformat(str(stamp)[:10])).days
        except ValueError:
            return False
        return age <= self.max_age_days

    # ---- 对外 -------------------------------------------------------

    def query(self, codes: list[str]) -> PriceResult:
        """先实时，失败或为空则降级到快照。"""
        live = self._fetch_live(codes)
        if live.quotes:
            return live

        diag = list(live.diagnostics)
        snap, stamp = self._read_snapshot()
        if not snap:
            diag.append("无可用快照")
            return PriceResult(missing=list(codes), source="none", diagnostics=diag)

        if not self._snapshot_age_ok(stamp):
            age = "未知"
            if stamp:
                try:
                    age = (date.today() - date.fromisoformat(str(stamp)[:10])).days
                except ValueError:
                    pass
            diag.append(f"快照已过期（{age} 天 > {self.max_age_days}）")
            return PriceResult(missing=list(codes), source="none", diagnostics=diag)

        res = PriceResult(source="snapshot", diagnostics=diag)
        for c in codes:
            if c in snap:
                res.quotes[c] = snap[c]
            else:
                res.missing.append(c)
        diag.append(f"已降级到快照（{stamp}）")
        return res

    def query_and_cache(self, codes: list[str]) -> PriceResult:
        """查询，实时成功时顺带更新快照。"""
        res = self.query(codes)
        if res.source == "live" and self.snapshot:
            self._write_snapshot(res.quotes)
        return res

    def _write_snapshot(self, quotes: dict[str, Quote]) -> None:
        assert self.snapshot
        store: dict = {}
        if self.snapshot.exists():
            try:
                store = json.loads(self.snapshot.read_text(encoding="utf-8")).get("parts", {})
            except json.JSONDecodeError:
                store = {}
        for code, q in quotes.items():
            store[code] = {
                "code": code, "model": q.model, "package": q.package,
                "stock": q.stock,
                "ladder": [{"from": t.start, "to": t.end, "cny": t.cny} for t in q.tiers],
                "datasheet": q.datasheet,
                "snapshot_date": q.as_of,
            }
        self.snapshot.parent.mkdir(parents=True, exist_ok=True)
        self.snapshot.write_text(
            json.dumps({"fetched_at": date.today().isoformat(),
                        "currency": "CNY", "source": API, "parts": store},
                       ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def bom_total(self, items: dict[str, int]) -> dict:
        """算一块板的 BOM 总价。

        每项按 ``Quote.payable`` 计算——即数量低于起订量时按起订量下单，
        而不是按实际颗数。这样算出来的是**实际要花的钱**，不是理论值。
        """
        res = self.query_and_cache(list(items))
        lines, total, unpriced = [], 0.0, []
        for code, count in sorted(items.items()):
            q = res.quotes.get(code)
            pay = q.payable(count) if q else None
            buy_qty, unit = pay if pay else (count, None)
            line = None if unit is None else round(unit * buy_qty, 4)
            lines.append({
                "code": code,
                "model": q.model if q else "",
                "need": count,
                "buy": buy_qty,
                "unit_cny": unit,
                "line_cny": line,
                "source": q.source if q else "none",
                "as_of": q.as_of if q else None,
            })
            if line is None:
                unpriced.append(code)
            else:
                total += line
        return {
            "lines": lines,
            "total_cny": None if unpriced else round(total, 4),
            "determined": not unpriced,
            "unpriced": unpriced,
            "source": res.source,
            "diagnostics": res.diagnostics,
        }

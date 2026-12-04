#!/usr/bin/env python3
"""把立创器件页面解析成真实 datasheet PDF 链接并下载。

立创（szlcsc.com）给的 ``Datasheet`` 字段是一个 HTML 页面，
真正的 PDF 藏在页面里的 ``<iframe src=...pdf>``。本脚本做两步转换：

    器件页面 URL -> 页面里的 .pdf 链接 -> 下载到本地

只做下载，不解析内容——解析交给人工确认 + ``tools/build_part.py``。
这是有意的：参数抽取必须可复核，不能全自动。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"
_PDF_RE = re.compile(r'https?://[^"\' ]*\.pdf', re.IGNORECASE)


def fetch_text(url: str, timeout: int = 45) -> str:
    r = subprocess.run(
        ["curl", "-sL", "-A", UA, url],
        capture_output=True, text=True, timeout=timeout,
    )
    if r.returncode != 0:
        raise RuntimeError(f"curl 失败({r.returncode}): {r.stderr.strip()[:200]}")
    return r.stdout


def resolve_pdf(page_url: str) -> str | None:
    """从立创器件页面里找出真实 PDF 链接。

    如果给的本来就是 PDF 直链（如 TI 官网），直接返回，不去抓页面。
    """
    if page_url.lower().split("?")[0].endswith(".pdf"):
        return page_url
    html = fetch_text(page_url)
    matches = _PDF_RE.findall(html)
    if not matches:
        return None
    # 同一个链接可能被 iframe 和脚本各引用一次，去重后取第一个
    seen: list[str] = []
    for m in matches:
        clean = m.replace("&amp;", "&")
        if clean not in seen:
            seen.append(clean)
    return seen[0]


def download(url: str, dest: Path) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["curl", "-sL", "-A", UA, "-o", str(dest), url],
                       capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"下载失败: {r.stderr.strip()[:200]}")
    return dest.stat().st_size


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("index", type=Path,
                    help="器件索引 JSON：{lcsc: 页面URL} 或 [{lcsc, datasheet_page}]")
    ap.add_argument("--out", type=Path, default=Path("data/datasheets"),
                    help="PDF 输出目录（默认 data/datasheets）")
    ap.add_argument("--resolve-only", action="store_true",
                    help="只解析链接，不下载")
    args = ap.parse_args(argv[1:])

    raw = json.loads(args.index.read_text(encoding="utf-8"))
    items = raw.items() if isinstance(raw, dict) else [
        (x["lcsc"], x["datasheet_page"]) for x in raw
    ]

    results = []
    for lcsc, page_url in items:
        row = {"lcsc": lcsc, "page": page_url}
        try:
            pdf = resolve_pdf(page_url)
            row["pdf"] = pdf
            if pdf and not args.resolve_only:
                dest = args.out / f"{lcsc}.pdf"
                row["bytes"] = download(pdf, dest)
                row["path"] = str(dest)
            print(f"{lcsc:10} {'OK' if pdf else 'NO-PDF'}  {pdf or ''}")
        except Exception as e:  # noqa: BLE001
            row["error"] = str(e)
            print(f"{lcsc:10} ERR  {e}")
        results.append(row)

    (args.out.parent / "datasheet-index.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    ok = sum(1 for r in results if r.get("pdf"))
    print(f"\n解析成功 {ok}/{len(results)}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

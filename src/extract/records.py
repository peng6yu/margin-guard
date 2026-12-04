"""L1 抽取层：把 .eprj3 目录工程解析成结构化数据。

设计前提（据官方 CLI 文档 cli-for-ai.md 第 9 节）：
  .esch2 / .epcb2 / .epan2 是「每行一条 JSON 记录」的文本流，格式为
      {"type":"<type>","ticket":<n>,"id":"<16位小写hex>"}||{<payload>}|
  行尾是 '|' + LF（不是 CRLF）。
  一个 .esch2 文件包含多个文档段，每段以 DOCHEAD 开头：
      SYMBOL -> FOOTPRINT -> DEVICE -> BLOB -> SCH_PAGE

关键设计约束：
  **字段语义随客户端版本变化**。本模块只做「结构解析 + 原样保留」，
  不对 payload 里的字段做任何语义假定。语义提取放在上层（rules / knowledge），
  且必须以上层显式声明所需字段为前提，缺失就报无法判定，绝不猜。

因此这里的产出是「记录流 + 索引」，不是「领域模型」。
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator


class RecordFormatError(ValueError):
    """记录流不符合 .esch2/.epcb2/.epan2 行格式。"""


class DeletionMarker:
    """行内数据为空字符串 —— 最终一致性框架的删除语义。

    官方格式说明：「删除是将内层数据置为空字符串（``||""``）」。
    真机文件里既有 ``{"type":"ATTR",...}|||``（body 为空），
    也可能出现 ``{"type":"ATTR",...}||""|``，两者含义相同。
    """

    __slots__ = ()

    def __repr__(self) -> str:
        return "<deleted>"


DELETED = DeletionMarker()


@dataclass(frozen=True)
class Record:
    """一条记录。payload 原样保留，不做字段假定。"""

    type: str
    ticket: int
    id: str
    body: dict[str, Any]
    # 该行是删除标记；body 为空字典，不代表真实数据
    deleted: bool = False

    def get(self, *path: str, default: Any = None) -> Any:
        """按路径取 payload 字段，缺失返回 default（不抛异常、不猜）。"""
        cur: Any = self.body
        for key in path:
            if not isinstance(cur, dict) or key not in cur:
                return default
            cur = cur[key]
        return cur


@dataclass
class Document:
    """一个 DOCHEAD 起始的文档段。"""

    doc_type: str
    uuid: str
    records: list[Record] = field(default_factory=list)

    @property
    def counts(self) -> Counter[str]:
        return Counter(r.type for r in self.records)

    def live_records(self) -> Iterator[Record]:
        """按最终一致性规则过滤后的记录流。

        同 ``type`` + ``id`` 只保留 ``ticket`` 最大的那条；该条若是删除标记，
        整个 (type, id) 被移除。``ticket`` 相同则后出现者胜（日志追加语义）。
        """
        best: dict[tuple[str, str], Record] = {}
        for r in self.records:
            key = (r.type, r.id)
            prev = best.get(key)
            if prev is None or r.ticket >= prev.ticket:
                best[key] = r
        for r in best.values():
            if not r.deleted:
                yield r


@dataclass
class SourceFile:
    """一个 .esch2 / .epcb2 / .epan2 文件。"""

    path: Path
    documents: list[Document] = field(default_factory=list)
    # 不属于任何 DOCHEAD 的记录（理论上不该有，出现即记录以便排查）
    orphans: list[Record] = field(default_factory=list)

    @property
    def doc_types(self) -> list[str]:
        return [d.doc_type for d in self.documents]

    def by_type(self, doc_type: str) -> list[Document]:
        return [d for d in self.documents if d.doc_type == doc_type]

    def all_records(self) -> Iterator[Record]:
        for d in self.documents:
            yield from d.records

    def all_live_records(self) -> Iterator[Record]:
        for d in self.documents:
            yield from d.live_records()


def split_line(line: str) -> tuple[dict[str, Any], dict[str, Any] | DeletionMarker]:
    """把一行记录拆成 (shell, body)。

    行格式： ``{"type":...}||{"payload":...}|``
    行尾那个 '|' 是格式的一部分，但**只有文件的最后一行可能没有它**——
    真机文件（lceda-pro 4.1.123 写出的 .esch2/.epcb2/.epan2）最后一条记录
    一律不带结尾 '|'，见 tests/test_extract.py 的真机回归用例。

    body 为空（``|||`` 或 ``||""|``）是删除标记，返回 ``DELETED``。

    不能简单地按 '||' 切一刀：payload 的字符串值里完全可能出现 '||'
    （备注、网络名、器件描述都可能带）。所以从左边找**第一个
    能让 shell 成功解析成 JSON 对象的 '||'** 作为分隔点。
    """
    s = line.rstrip("\r\n")
    if not s:
        raise RecordFormatError("空行")
    core = s[:-1] if s.endswith("|") else s

    shell: dict[str, Any] | None = None
    body_s = ""
    start = 0
    while True:
        idx = core.find("||", start)
        if idx < 0:
            break
        cand = core[:idx]
        try:
            parsed = json.loads(cand)
        except json.JSONDecodeError:
            start = idx + 1
            continue
        if isinstance(parsed, dict):
            shell = parsed
            body_s = core[idx + 2:]
            break
        start = idx + 1

    if shell is None:
        raise RecordFormatError(
            f"找不到能解析成对象的 shell||body 分隔点: {s[:120]!r}"
        )

    stripped = body_s.strip()
    # 删除标记只认两种写法：``|||``（body 为空）与 ``||""|``。
    # 不能对任意空白放宽——那会把真正损坏的行静默吞掉。
    if stripped in ("", '""'):
        return shell, DELETED
    try:
        body = json.loads(body_s)
    except json.JSONDecodeError as e:
        raise RecordFormatError(f"body 不是合法 JSON: {e}; {body_s[:120]!r}") from e
    if not isinstance(body, dict):
        raise RecordFormatError(f"body 应为对象: {body_s[:120]!r}")
    return shell, body


def parse_file(path: Path | str, *, strict: bool = True) -> SourceFile:
    """解析单个 .esch2 / .epcb2 / .epan2 文件。

    strict=True 时任何格式错误立即抛异常（用于开发与 CI）；
    strict=False 时跳过坏行并继续（用于处理真实世界的脏数据）。
    """
    path = Path(path)
    raw = path.read_text(encoding="utf-8")
    sf = SourceFile(path=path)
    current: Document | None = None

    for lineno, line in enumerate(raw.split("\n"), start=1):
        if not line.strip():
            continue
        try:
            shell, body = split_line(line)
        except RecordFormatError as e:
            if strict:
                raise RecordFormatError(f"{path.name}:{lineno}: {e}") from e
            continue

        rtype = shell.get("type")
        if not isinstance(rtype, str):
            if strict:
                raise RecordFormatError(f"{path.name}:{lineno}: 缺少 type 字段")
            continue

        if body is DELETED:
            # 删除标记：最终一致性里它表示「同 type+id 的旧记录作废」。
            # 真实工程里大量存在，属于正常数据，不是坏行。
            rec = Record(
                type=rtype,
                ticket=shell.get("ticket", 0),
                id=str(shell.get("id", "")),
                body={},
                deleted=True,
            )
            if current is None:
                sf.orphans.append(rec)
            else:
                current.records.append(rec)
            continue

        rec = Record(
            type=rtype,
            ticket=shell.get("ticket", 0),
            id=str(shell.get("id", "")),
            body=body,
        )

        if rtype == "DOCHEAD":
            # docType / uuid 都在 body 里（真机 4.1.123 与 TDocHead 定义一致）。
            # 外壳可能有 ticket 但**没有 id**，所以 uuid 只从 body 取；
            # 兼容极老的把字段放在壳里的写法，但不拿壳 id 冒充 uuid。
            doc_type = (
                body.get("docType")
                or shell.get("docType")
                or body.get("doc_type")
                or ""
            )
            uuid = body.get("uuid") or shell.get("uuid") or ""
            current = Document(doc_type=str(doc_type), uuid=str(uuid))
            sf.documents.append(current)
            continue

        if current is None:
            sf.orphans.append(rec)
        else:
            current.records.append(rec)

    return sf


# 各类源文件的扩展名
SOURCE_SUFFIXES = {".esch2", ".epcb2", ".epan2"}


def classify(sf: SourceFile) -> str:
    """.esch2 -> sch, .epcb2 -> pcb, .epan2 -> panel。"""
    return {".esch2": "sch", ".epcb2": "pcb", ".epan2": "panel"}.get(
        sf.path.suffix.lower(), "unknown"
    )

from __future__ import annotations

"""
Protobuf（二进制 wire format）启发式文本提取。

目标：
- 不做字段语义解析，只抓取“像人类可读文本”的字符串片段
- 用于会话 lastMessage 与消息内容的预览

设计参考：Android 端 Kotlin 版本（ProtobufTextExtractor）。
"""

from dataclasses import dataclass


MAX_SCAN_BYTES: int = 64 * 1024
MAX_STEPS: int = 512
MAX_DEPTH: int = 3
MAX_NESTED_LEN: int = 4 * 1024


def extract_best_text(data: bytes | None, *, max_chars: int = 120) -> str | None:
    if not data:
        return None
    limit = min(len(data), MAX_SCAN_BYTES)
    candidates: set[str] = set()
    _collect_strings(data, 0, limit, 0, candidates)
    # 额外加入 gtip/xml-like 兜底候选：即使 protobuf 能解出完整 <gtip ...>，
    # 我们也倾向用更短的 txt="..." 作为预览。
    gtip_text = _extract_gtip_like_text(data[:limit], max_chars=max_chars)
    if gtip_text:
        candidates.add(gtip_text)
    if not candidates:
        return None

    best: str | None = None
    best_score = -10**9
    for raw in candidates:
        s = raw.strip()
        if not s:
            continue
        if len(s) > max_chars:
            s = s[:max_chars]
        sc = _score(s)
        if sc > best_score:
            best_score = sc
            best = s
    return best


def _extract_gtip_like_text(data: bytes, *, max_chars: int) -> str | None:
    """
    gtip/xml-like 文本兜底提取：
    - 优先抽取 <nor txt="..."> / txt="..." 内的内容
    - 不做完整 XML 解析（只读前缀、线性扫描、可控成本）
    """

    def extract_attr_values(marker: bytes, *, max_items: int = 6, max_value_bytes: int = 160) -> list[str]:
        out: list[str] = []
        i = 0
        mlen = len(marker)
        while i >= 0 and i < len(data) and len(out) < max_items:
            pos = data.find(marker, i)
            if pos < 0:
                break
            start = pos + mlen
            end = data.find(b'"', start)
            if end < 0:
                break
            raw = data[start:end]
            if raw:
                raw = raw[:max_value_bytes]
                try:
                    s = raw.decode("utf-8", errors="strict")
                except Exception:
                    s = raw.decode("utf-8", errors="ignore")
                s = s.strip()
                if s:
                    out.append(s)
            i = end + 1
        # 去重保持顺序
        seen = set()
        uniq: list[str] = []
        for s in out:
            if s in seen:
                continue
            seen.add(s)
            uniq.append(s)
        return uniq

    # 常见：<nor txt="..."/> / <img alt="..."/> / txt="..."
    # - txt：提示/正文
    # - alt：戳一戳/拍一拍等交互消息常见
    alts = extract_attr_values(b'alt="')
    texts = extract_attr_values(b'txt="')
    if not texts and not alts:
        return None

    merged_parts: list[str] = []
    for s in (alts + texts):
        if s and s.strip():
            merged_parts.append(s.strip())
    # 去重保持顺序
    seen = set()
    uniq: list[str] = []
    for s in merged_parts:
        if s in seen:
            continue
        seen.add(s)
        uniq.append(s)

    merged = " ".join(uniq)
    merged = merged.strip()
    if not merged:
        return None
    if len(merged) > max_chars:
        return merged[:max_chars] + "…"
    return merged


@dataclass(frozen=True, slots=True)
class _VarintResult:
    value: int
    next_index: int


def _read_varint(data: bytes, start: int, end: int) -> _VarintResult | None:
    i = start
    shift = 0
    result = 0
    while i < end and shift < 64:
        b = data[i]
        result |= (b & 0x7F) << shift
        i += 1
        if (b & 0x80) == 0:
            return _VarintResult(value=result, next_index=i)
        shift += 7
    return None


def _collect_strings(data: bytes, start: int, end: int, depth: int, out: set[str]) -> None:
    if depth > MAX_DEPTH:
        return

    i = start
    steps = 0
    while i < end and steps < MAX_STEPS:
        key = _read_varint(data, i, end)
        if key is None:
            break
        i = key.next_index

        wire_type = int(key.value & 0x7)
        if wire_type == 0:
            v = _read_varint(data, i, end)
            if v is None:
                break
            i = v.next_index
        elif wire_type == 1:
            if i + 8 > end:
                break
            i += 8
        elif wire_type == 2:
            len_res = _read_varint(data, i, end)
            if len_res is None:
                break
            i = len_res.next_index
            ln = int(len_res.value)
            if ln < 0 or i + ln > end:
                break
            slice_start = i
            slice_end = i + ln
            slice_len = ln

            txt = _decode_utf8_if_likely_text(data, slice_start, slice_len)
            if txt:
                out.add(txt)

            # 小片段递归扫描，避免富媒体大包导致 CPU 过载
            if depth < MAX_DEPTH and 2 <= slice_len <= MAX_NESTED_LEN:
                _collect_strings(data, slice_start, slice_end, depth + 1, out)

            i = slice_end
        elif wire_type == 5:
            if i + 4 > end:
                break
            i += 4
        else:
            break

        steps += 1


def _decode_utf8_if_likely_text(data: bytes, offset: int, ln: int) -> str | None:
    if ln <= 0:
        return None

    # 性能与体验权衡：超长字段只解码前缀并加省略号
    decode_len = min(ln, 2048)
    chunk = data[offset : offset + decode_len]

    text: str | None = None
    try:
        text = chunk.decode("utf-8", errors="strict")
    except Exception:
        try:
            text = chunk.decode("utf-8", errors="replace")
        except Exception:
            return None

    s = text.strip()
    if not s:
        return None
    if not _looks_like_human_text(s):
        return None
    return (s + "…") if ln > decode_len else s


def _looks_like_human_text(s: str) -> bool:
    if not s:
        return False

    printable = 0
    control = 0
    letters_or_digits = 0
    has_cjk = False

    for ch in s:
        code = ord(ch)
        if ch in ("\n", "\r", "\t"):
            printable += 1
        elif 0x20 <= code <= 0x7E:
            printable += 1
        elif 0x4E00 <= code <= 0x9FFF:
            printable += 1
            has_cjk = True
        elif ch.isalnum():
            printable += 1
        elif ch.isprintable():
            printable += 1
        else:
            control += 1

        if ch.isalnum():
            letters_or_digits += 1

    if control > 0:
        return False
    if not has_cjk and letters_or_digits == len(s) and len(s) >= 32:
        return False
    return printable >= max(1, len(s) // 2)


def _score(s: str) -> int:
    sc = 0
    sc += min(len(s), 200)
    if any(0x4E00 <= ord(ch) <= 0x9FFF for ch in s):
        sc += 40
    if any(ch.isalnum() for ch in s):
        sc += 10
    if "\n" in s:
        sc -= 10
    # 明显的“标记/URL 噪声”降权：更偏向展示纯文本摘要
    if s.lstrip().startswith("<gtip"):
        sc -= 500
    if "<" in s or ">" in s:
        sc -= 80
        sc -= min(60, s.count("<") * 6)
    if "http" in s or "mqqapi://" in s:
        sc -= 60
    return sc

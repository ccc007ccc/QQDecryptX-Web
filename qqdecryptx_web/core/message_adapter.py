from __future__ import annotations

"""
NTQQ 消息内容适配器（极速、无全量解析）。

设计目标：
- 只基于：msgType + BLOB 前缀 + 已提取文本（可选）做启发式判断
- 未识别消息也必须返回可读摘要（便于你回传样本做适配）
"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AdaptedContent:
    preview: str | None
    summary: str | None

    def __post_init__(self) -> None:
        if (self.preview is None or not self.preview.strip()) and (self.summary is None or not self.summary.strip()):
            raise ValueError("AdaptedContent 至少应包含 preview 或 summary")


@dataclass(frozen=True, slots=True)
class _Rule:
    id: str
    tag: str
    msg_types: tuple[int, ...] = ()
    any_text: tuple[str, ...] = ()
    any_ascii: tuple[str, ...] = ()
    prefer_tag_prefix: bool = False


RULES: tuple[_Rule, ...] = (
    _Rule(id="recall", tag="[撤回]", any_text=("撤回了一条消息", "已撤回"), prefer_tag_prefix=True),
    _Rule(id="poke", tag="[戳一戳]", any_text=("戳了戳", "戳一戳", "拍了拍", "敲了敲", "抱了抱"), prefer_tag_prefix=True),
    _Rule(
        id="call",
        tag="[通话]",
        any_text=("语音通话", "视频通话", "通话已结束", "通话结束", "通话时长", "取消了通话", "未接听"),
        prefer_tag_prefix=True,
    ),
    _Rule(
        id="image",
        tag="[图片]",
        # 某些图片消息在提取文本时只剩下 /download?appid=...（无 [图片] 前缀）
        # 这种场景下我们仍然希望 UI 将其标记为图片，媒体实际展示交给 service 层去解析本地缓存或生成 download 链接。
        any_text=("[图片]", "/download?appid=", "multimedia.nt.qq.com.cn/download"),
        any_ascii=(".jpg", ".jpeg", ".png", ".gif", ".webp", "image/", "thumbnail", "thumb", "pic"),
        prefer_tag_prefix=True,
    ),
    _Rule(
        id="voice",
        tag="[语音]",
        any_text=("[语音]",),
        any_ascii=(".amr", ".silk", ".opus", "audio/", "ptt", "voice"),
        prefer_tag_prefix=True,
    ),
    _Rule(
        id="video",
        tag="[视频]",
        any_text=("[视频]",),
        any_ascii=(".mp4", ".mov", ".mkv", "video/"),
        prefer_tag_prefix=True,
    ),
    _Rule(
        id="file",
        tag="[文件]",
        any_text=("[文件]",),
        any_ascii=(".pdf", ".doc", ".docx", ".xls", ".xlsx", ".zip", "application/", "file"),
        prefer_tag_prefix=True,
    ),
    _Rule(id="location", tag="[位置]", any_text=("[位置]",), any_ascii=("latitude", "longitude", "geo:"), prefer_tag_prefix=True),
)


def adapt(
    *,
    msg_type: int | None,
    blob_prefix_ascii_lower: str | None,
    content_bytes: int | None,
    extracted_text: str | None,
    unknown_text_max_chars: int = 64,
) -> AdaptedContent:
    text = (extracted_text or "").strip() or None
    bytes_len = content_bytes if (content_bytes is not None and content_bytes > 0) else None

    if text is not None:
        lower = text.lower()
        looks_like_media_link = (
            lower.startswith("/download?")
            or ("download?appid=" in lower)
            or ("multimedia.nt.qq.com.cn" in lower)
            or ("fileid=" in lower)
        )
        by_text = _match_by_text(text)
        if by_text and by_text.prefer_tag_prefix and not text.startswith(by_text.tag):
            # 媒体 download 链接通常非常长；在气泡里直接拼接会极度影响可读性。
            # 这里对图片/视频等媒体类优先只展示 tag，把原始链接留给“源数据/媒体链接”。
            if looks_like_media_link and by_text.id in ("image", "video"):
                return AdaptedContent(preview=by_text.tag, summary=None)
            return AdaptedContent(preview=f"{by_text.tag}{text}", summary=None)

        if _should_probe_binary_for_text(text):
            by_bytes = _match_by_type_or_bytes(msg_type, blob_prefix_ascii_lower)
            if by_bytes:
                if looks_like_media_link and by_bytes.id in ("image", "video"):
                    return AdaptedContent(preview=by_bytes.tag, summary=None)
                preview = (
                    f"{by_bytes.tag}{text[:32]}"
                    if (by_bytes.prefer_tag_prefix and not text.startswith(by_bytes.tag))
                    else by_bytes.tag
                )
                return AdaptedContent(preview=preview, summary=None)

        return AdaptedContent(preview=text, summary=None)

    by_bytes = _match_by_type_or_bytes(msg_type, blob_prefix_ascii_lower)
    if by_bytes:
        return AdaptedContent(preview=by_bytes.tag, summary=None)

    return AdaptedContent(
        preview=None,
        summary=_build_unknown_summary(
            msg_type=msg_type,
            content_bytes=bytes_len,
            prefix_len=(len(blob_prefix_ascii_lower) if blob_prefix_ascii_lower else 0),
            unknown_text=None,
            unknown_text_max_chars=unknown_text_max_chars,
        ),
    )


def _match_by_text(text: str) -> _Rule | None:
    for rule in RULES:
        if not rule.any_text:
            continue
        for kw in rule.any_text:
            if kw and kw in text:
                return rule
    return None


def _match_by_type_or_bytes(msg_type: int | None, ascii_lower: str | None) -> _Rule | None:
    if msg_type is not None:
        for rule in RULES:
            if rule.msg_types and msg_type in rule.msg_types:
                return rule
    if not ascii_lower:
        return None
    for rule in RULES:
        if not rule.any_ascii:
            continue
        for kw in rule.any_ascii:
            if kw and kw in ascii_lower:
                return rule
    return None


def _should_probe_binary_for_text(text: str) -> bool:
    # 例外：媒体类 download 链接通常很长（fileid/rkey），但仍应允许根据 bytes 前缀判定为图片/视频等。
    lower = text.lower()
    looks_like_media_link = (
        lower.startswith("/download?")
        or ("download?appid=" in lower)
        or ("fileid=" in lower)
        or ("multimedia.nt.qq.com.cn" in lower)
    )
    if len(text) > 64 and not looks_like_media_link:
        return False
    if any(ch.isspace() for ch in text):
        return False
    if any(0x4E00 <= ord(ch) <= 0x9FFF for ch in text):
        return False
    return True


def _build_unknown_summary(
    *,
    msg_type: int | None,
    content_bytes: int | None,
    prefix_len: int,
    unknown_text: str | None,
    unknown_text_max_chars: int,
) -> str:
    safe_text = None
    if unknown_text:
        t = unknown_text.strip()
        if t:
            safe_text = (t if len(t) <= unknown_text_max_chars else t[:unknown_text_max_chars] + "…")

    parts = [
        "[未解析]",
        f"type={msg_type if msg_type is not None else 'null'}",
        f"bytes={content_bytes if content_bytes is not None else 'null'}",
        f"prefix={prefix_len}",
    ]
    if safe_text:
        parts.append(f"text={safe_text}")
    return " ".join(parts)


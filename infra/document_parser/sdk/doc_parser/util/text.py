from __future__ import annotations

ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff\u00ad"), None)


def clean_text(text: str) -> str:
    if not text:
        return ""
    text = text.translate(ZERO_WIDTH)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text.strip()


def garbled_count(text: str) -> int:
    n = text.count("\ufffd")
    n += sum(1 for ch in text if ord(ch) < 32 and ch not in "\n\t\r")
    return n

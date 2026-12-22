from __future__ import annotations


class IdSeq:
    def __init__(self, prefix: str = "e") -> None:
        self.prefix = prefix
        self.n = 0

    def next(self) -> str:
        self.n += 1
        return f"{self.prefix}{self.n}"

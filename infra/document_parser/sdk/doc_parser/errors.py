from __future__ import annotations


class ParserError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class EngineMissing(ParserError):
    def __init__(self, engine: str) -> None:
        super().__init__("ENGINE_MISSING", f"{engine} is not installed")
        self.engine = engine

"""Positions refer to raw bytes. The parser sees Unicode with normalized LF."""
from array import array
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Span:
    file: str
    line: int
    col: int
    start: int
    end: int


NO_SPAN = Span("", 0, 0, 0, 0)


class SourceFile:
    def __init__(self, name: str, raw: bytes):
        from .diagnostics import Diagnostic
        self.name = name
        self.raw = raw
        if raw.startswith(b"\xef\xbb\xbf"):
            raise Diagnostic("E_UTF8", Span(name, 1, 1, 0, 3))
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            prefix = raw[:exc.start].decode("utf-8")
            span = Span(name, 1 + prefix.count("\n"), 1 + len(prefix.rsplit("\n", 1)[-1]),
                        exc.start, exc.end)
            raise Diagnostic("E_UTF8", span) from None

        self.text = text.replace("\r\n", "\n")
        self.lines = [0]
        self.offsets = array("Q", [0])
        pos = 0
        for index, char in enumerate(self.text):
            if char == "\n":
                self.lines.append(index + 1)
                if raw[pos] == 13:
                    pos += 1
            pos += len(char.encode("utf-8"))
            self.offsets.append(pos)

    @classmethod
    def read(cls, path: Path):
        return cls(path.name, path.read_bytes())

    def span(self, start: int, end: int) -> Span:
        line = bisect_right(self.lines, start)
        return Span(self.name, line, start - self.lines[line - 1] + 1,
                    self.offsets[start], self.offsets[end])

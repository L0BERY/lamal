"""The versioned schema is also the single source of phase/code mappings."""
from dataclasses import asdict
import json
from pathlib import Path

from .source import Span, NO_SPAN

ROOT = Path(__file__).resolve().parents[2]
_schema = json.loads((ROOT / "spec/diagnostic.schema.json").read_text(encoding="utf-8"))
PHASE = {code: item["properties"]["phase"]["const"]
         for item in _schema["oneOf"] for code in item["properties"]["code"]["enum"]}
RUN_CODES = {code for code, phase in PHASE.items() if phase == "run"}


class Diagnostic(Exception):
    def __init__(self, code: str, span: Span = NO_SPAN, **fields):
        self.code = code
        self.span = span
        self.info = dict(v=1, phase=PHASE[code], code=code, **asdict(span), **fields)
        super().__init__(code)

    @property
    def status(self):
        if self.code == "E_USAGE":
            return 64
        return {"tool": 70, "build": 70, "input": 3, "run": 3,
                "test": 2, "verify": 4}.get(PHASE[self.code], 1)

    def json(self, compact=False):
        data = self.info
        if compact:
            got = data.get("got")
            if self.code == "E_HOLE":
                got = [data["hole"], data["scope"], data.get("related", [])]
            data = [self.code, self.span.file, self.span.start, self.span.end, data.get("exp"), got]
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"))

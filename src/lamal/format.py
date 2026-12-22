from .parser import DECL, SECTION
from .syntax import Module


def format_module(module: Module, *, comments=True) -> str:
    lines = []
    words = []
    previous = None

    def flush():
        if words:
            lines.append("".join(words))
            words.clear()

    for token in module.tokens:
        kind = token.kind
        if kind in DECL | SECTION | {"EOF"}:
            flush()
            if lines and kind in {"fn", "type", "enum"}:
                lines.append("")
        if comments and token.comments:
            flush()
            lines.extend(token.comments)
        if kind == "EOF":
            break
        if words and previous not in {"(", "["} and kind not in {")", "]"}:
            words.append(" ")
        words.append(token.text)
        previous = kind
    return "\n".join(lines) + "\n"

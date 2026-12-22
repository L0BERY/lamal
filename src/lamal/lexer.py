import re

from .diagnostics import Diagnostic
from .ops import KEYWORDS
from .source import SourceFile
from .syntax import Token

# Match a whole atom first. In particular -0 and joined tokens like x+1 cannot
# accidentally turn into several individually legal tokens.
_PART = re.compile(r'[ \t\n]+|#[^\n\x00\r]*|[()[\]]|"(?:[^"\\\x00-\x1f]|\\["\\nrt])*"|[^ \t\n\r\x00()[\]#"]+')
_CLASSES = [(name, re.compile(pattern).fullmatch) for name, pattern in (
    ("NUMBER", r"0|-?[1-9][0-9]*"),
    ("REAL", r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+(?:[eE][+-]?[0-9]+)?|[eE][+-]?[0-9]+)"),
    ("NAME", r"[a-z][a-z0-9_]*"),
    ("CLASS", r"[A-Z][a-zA-Z0-9]*"),
    ("ERROR", r"E_[A-Z][A-Z0-9_]*"),
    ("QNAME", r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*"),
    ("QCLASS", r"[a-z][a-z0-9_]*\.[A-Z][a-zA-Z0-9]*"),
)]


def _classify(atom):
    if atom in KEYWORDS or atom in {"(", ")", "[", "]", "?"}:
        return atom
    if atom.startswith('"'):
        return "STRING"
    for kind, match in _CLASSES:
        if match(atom):
            if "." in atom and KEYWORDS.intersection(atom.split(".")):
                return None
            return kind
    return None


def lex(source: SourceFile) -> tuple[Token, ...]:
    tokens, comments = [], []
    pos = 0
    needs_space = False
    while pos < len(source.text):
        match = _PART.match(source.text, pos)
        if not match:
            raise Diagnostic("E_LEX", source.span(pos, pos + 1))
        atom = match.group()
        if atom[0] in " \t\n#":
            if atom[0] == "#":
                comments.append(atom)
            needs_space = False
        else:
            span = source.span(pos, match.end())
            kind = _classify(atom)
            bracket = atom in {"(", ")", "[", "]"}
            if not kind or (needs_space and not bracket):
                raise Diagnostic("E_LEX", span)
            tokens.append(Token(kind, atom, span, tuple(comments)))
            comments.clear()
            needs_space = not bracket
        pos = match.end()
    tokens.append(Token("EOF", "", source.span(pos, pos), tuple(comments)))
    return tuple(tokens)

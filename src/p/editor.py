"""Local edits apply to one source snapshot. No file is written by these functions."""
import json
import re

from .check import contract
from .diagnostics import Diagnostic
from .modules import Project, Session
from .parser import Parser
from .source import SourceFile
from .types import spelling


def batch(raw):
    def unique(pairs):
        items = dict(pairs)
        if len(items) != len(pairs):
            raise ValueError("duplicate hole")
        return items

    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
        if not isinstance(data, dict) or not data:
            raise ValueError("nonempty object required")
        patches = {}
        for key, text in data.items():
            if not re.fullmatch("0|[1-9][0-9]*", key) or not isinstance(text, str):
                raise ValueError("invalid patch")
            patches[int(key)] = text.encode("utf-8")
        return patches
    except (ValueError, RecursionError):
        raise Diagnostic("E_PATCH") from None


def replacement(raw, span):
    try:
        parser = Parser(SourceFile(span.file, raw))
        if any(t.comments or t.kind == "?" for t in parser.tokens):
            raise Diagnostic("E_PATCH", span)
        node = parser.expr()
        if parser.here.kind != "EOF":
            raise Diagnostic("E_PATCH", span)
        return node
    except Diagnostic:
        raise Diagnostic("E_PATCH", span) from None


def fill(session: Session, project: Project, patches: dict[int, bytes]) -> Project:
    if not patches or any(i < 0 or i >= len(project.holes) for i in patches):
        raise Diagnostic("E_PATCH", reason="unknown hole")
    original = project.root.source.raw
    chunks, shapes = [], {}
    pos = 0
    for i, raw in sorted(patches.items()):
        span = project.holes[i].span
        node = replacement(raw, span)
        shapes[span.start] = node.shape()
        chunks.extend((original[pos:span.start], raw.strip(b" \t\r\n")))
        pos = span.end
    chunks.append(original[pos:])

    def expected(node):
        if node.text == "?" and node.span.start in shapes:
            return shapes[node.span.start]
        return node.tag, node.text, tuple(expected(c) for c in node.children)

    try:
        updated = session.analyze(project.root.path, partial=True,
                                  raw=b"".join(chunks), snapshot=project)
    except Diagnostic as exc:
        if exc.code in ("E_SYNTAX", "E_LEX"):
            raise Diagnostic("E_PATCH", exc.span) from None
        raise
    before = tuple(expected(node) for node in project.root.tree.declarations)
    after = tuple(node.shape() for node in updated.root.tree.declarations)
    if before != after:
        raise Diagnostic("E_PATCH")
    return updated


def contexts(project):
    """Expose the enclosing expression and callable signatures, never tests or other bodies."""
    root = project.root
    calls = {}
    for module in (*root.uses, root.name):
        for sig in project.units[module].exports.values():
            key = sig.name if module == root.name else f"{module}.{sig.name}"
            calls[key] = [[spelling(kind, root.name) for _, kind in sig.args],
                          spelling(sig.ret, root.name)]
    sections = []
    for fn in root.tree.declarations:
        if fn.tag != "fn":
            continue
        signature = root.exports[fn.children[1].text]
        for item in fn.children[2:]:
            if item.tag not in ("group", "test"):
                sections.append((item, signature))
    cursor = 0
    for hole in project.holes:
        while cursor + 1 < len(sections) and sections[cursor + 1][0].span.start < hole.span.start:
            cursor += 1
        section, sig = sections[cursor]
        yield {"diagnostic": hole.info, "function": sig.public(root.name), "section": section.tag,
               "expression": contract(section.children[-1]), "calls": calls}

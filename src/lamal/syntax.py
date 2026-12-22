"""Syntax trees retain every token separately for lossless comment handling."""
from dataclasses import dataclass

from .source import Span


@dataclass(frozen=True, slots=True)
class Token:
    kind: str
    text: str
    span: Span
    comments: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Node:
    tag: str
    token: Token
    children: tuple["Node", ...] = ()

    @property
    def text(self):
        return self.token.text

    @property
    def span(self):
        # The leading token is the diagnostic anchor of this node.
        return self.token.span

    def shape(self):
        return self.tag, self.text, tuple(c.shape() for c in self.children)


@dataclass(frozen=True)
class Module:
    declarations: tuple[Node, ...]
    tokens: tuple[Token, ...]

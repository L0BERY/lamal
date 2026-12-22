"""Recursive descent over the complete draft syntax, independent of symbol tables."""
from .diagnostics import Diagnostic
from .lexer import lex
from .ops import FORMS, TYPE_FORMS
from .source import SourceFile
from .syntax import Module, Node, Token

DECL = {"use", "type", "enum", "fn"}
SECTION = {"in", "let", "assert", "return", "out", "test"}
TYPE_START = set(TYPE_FORMS) | {"CLASS", "QCLASS", "["}
ATOM = {"NAME", "NUMBER", "REAL", "STRING", "true", "false", "result", "?"}
EXPR_START = ATOM | set(FORMS) | {"(", "[", "match"}


class Parser:
    def __init__(self, source: SourceFile):
        self.tokens = lex(source)
        self.index = 0
        self.errors = []

    @property
    def here(self):
        return self.tokens[self.index]

    def error(self, expected):
        raise Diagnostic("E_SYNTAX", self.here.span, exp=expected, got=self.here.text or "EOF")

    def take(self, *kinds) -> Token:
        token = self.here
        if token.kind not in kinds:
            self.error("|".join(kinds))
        self.index += 1
        return token

    def leaf(self, *kinds):
        return Node("token", self.take(*kinds))

    def parts(self, form, depth):
        children = []
        for role in form:
            if role == "e":
                child = self.expr(depth + 1)
            elif role == "t":
                child = self.type_node()
            elif role == "n":
                child = self.leaf("NUMBER")
            elif role == "v":
                child = self.leaf("NAME")
            else:
                child = self.leaf("NAME", "QNAME")
            children.append(child)
        return tuple(children)

    def type_node(self, depth=0):
        if depth > 64:
            raise Diagnostic("E_DEPTH", self.here.span)
        token = self.here
        if token.kind not in TYPE_START:
            self.error("type")
        self.index += 1
        if token.kind == "[":
            token = self.take("tuple")
            items = [self.type_node(depth + 1), self.type_node(depth + 1)]
            while self.here.kind != "]":
                items.append(self.type_node(depth + 1))
            self.take("]")
            return Node("type", token, tuple(items))
        children = tuple(self.leaf("NUMBER") if role == "n" else self.type_node(depth + 1)
                         for role in TYPE_FORMS.get(token.kind, ""))
        return Node("type", token, children)

    def expr(self, depth=0):
        if depth > 64:
            raise Diagnostic("E_DEPTH", self.here.span)
        token = self.here
        k = token.kind
        if k not in EXPR_START:
            self.error("expression")
        self.index += 1
        if k in ATOM:
            return Node("atom", token)
        if k in FORMS:
            return Node("op", token, self.parts(FORMS[k], depth))
        if k == "match":
            value = self.expr(depth + 1)
            variant = self.take("some", "ok")
            left = self.parts("tve", depth)
            if variant.kind == "some":
                self.take("none")
                right = self.parts("e", depth)
            else:
                self.take("err")
                right = self.parts("tve", depth)
            return Node(variant.kind + "_match", token, (value, *left, *right))
        if k == "(":
            target = self.leaf("NAME", "QNAME", "CLASS", "QCLASS")
            tag = "call" if target.token.kind in {"NAME", "QNAME"} else "construct"
            items = [target]
            close = ")"
        else:
            tag = self.take("array", "vec", "dict", "set", "tuple").kind
            items = list(self.parts("ee" if tag == "tuple" else TYPE_FORMS[tag], depth))
            close = "]"
        while self.here.kind != close:
            items.append(self.expr(depth + 1))
        self.take(close)
        return Node(tag, token, tuple(items))

    def group(self):
        ty = self.type_node()
        names = [self.leaf("NAME")]
        while self.here.kind == "NAME":
            names.append(self.leaf("NAME"))
        return Node("group", ty.token, (ty, *names))

    def test_constants(self):
        # Parse expressions to distinguish E_LITERAL from malformed syntax later.
        items = []
        while self.here.kind in EXPR_START:
            items.append(self.expr())
        if self.here.kind == "fails":
            self.take("fails")
            items.append(Node("failure", self.take("ERROR")))
        return tuple(items)

    def section(self):
        token = self.take(*sorted(SECTION))
        if token.kind == "let":
            children = (self.type_node(), self.leaf("NAME"), self.expr())
        elif token.kind == "test":
            children = self.test_constants()
        else:
            children = (self.expr(),)
        return Node(token.kind, token, children)

    def declaration(self):
        if self.here.kind == "use":
            return Node("use", self.take("use"), (self.leaf("NAME"),))
        if self.here.kind == "enum":
            token = self.take("enum")
            children = [self.leaf("CLASS"), self.leaf("NAME")]
            while self.here.kind == "NAME":
                children.append(self.leaf("NAME"))
            return Node("enum", token, tuple(children))
        if self.here.kind == "type":
            token = self.take("type")
            children = [self.leaf("CLASS"), self.group()]
            while self.here.kind in TYPE_START:
                children.append(self.group())
            return Node("record", token, tuple(children))
        token = self.take("fn")
        children = [self.type_node(), self.leaf("NAME")]
        while self.here.kind in TYPE_START:
            children.append(self.group())
        if self.here.kind == "in":
            children.append(self.section())
        while self.here.kind in {"let", "assert"}:
            children.append(self.section())
        if self.here.kind != "return":
            self.error("return")
        children.append(self.section())
        if self.here.kind == "out":
            children.append(self.section())
        while self.here.kind == "test":
            children.append(self.section())
        return Node("fn", token, tuple(children))

    def synchronize(self):
        # Preserve subsequent declarations and check remaining sections in isolation.
        while self.here.kind not in DECL | {"EOF"}:
            if self.here.kind in SECTION:
                try:
                    self.section()
                except Diagnostic as exc:
                    self.errors.append(exc)
            else:
                self.index += 1

    def module(self, *, recover=False):
        decls = []
        started = False
        while self.here.kind != "EOF":
            before = self.index
            try:
                if started and self.here.kind == "use":
                    self.error("declaration")
                decl = self.declaration()
                decls.append(decl)
                started |= decl.tag != "use"
            except Diagnostic as exc:
                if not recover:
                    raise
                self.errors.append(exc)
                if self.index == before:
                    self.index += 1
                self.synchronize()
        if not started and not self.errors:
            if not recover:
                self.error("declaration")
            self.errors.append(Diagnostic("E_SYNTAX", self.here.span, exp="declaration", got="EOF"))
        return Module(tuple(decls), self.tokens)


def parse(source: SourceFile) -> Module:
    return Parser(source).module()

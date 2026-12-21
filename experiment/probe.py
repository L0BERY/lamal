"""Feasibility experiment. Validate one typed function and emit a native executable via C11."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import NamedTuple


# Each operation has a result type, argument types and a C expression.
OPS = {
    **{op: ("int", ("int", "int"), f"checked({{}} {op} {{}})") for op in "+-*"},
    **{op: ("bool", ("int", "int"), f"({{}} {op} {{}})") for op in ("<", ">", "<=", ">=", "==", "!=")},
    "div": ("int", ("int", "int"), "divide({}, {})"),
    "min": ("int", ("int", "int"), "low({}, {})"),
    "max": ("int", ("int", "int"), "high({}, {})"),
    "and": ("bool", ("bool", "bool"), "({} && {})"),
    "or": ("bool", ("bool", "bool"), "({} || {})"),
    "not": ("bool", ("bool",), "(!{})"),
}
TYPES = {"int", "bool"}
RESERVED = TYPES | OPS.keys() | set("fn in let return out test true false result if".split())


class Token(NamedTuple):
    text: str
    line: int
    col: int


class Invalid(Exception):
    def __init__(self, token, code, **data):
        self.info = dict(code=code, line=token.line, col=token.col, **data)
        super().__init__(json.dumps(self.info, separators=(",", ":")))


class Compiler:
    def __init__(self, source):
        tokens = [Token(m.group(), i, m.start()+1)
                  for i, line in enumerate(source.split("\n"), 1)
                  for m in re.finditer(r"\S+", line)]
        eof = Token("", source.count("\n")+1, len(source.rsplit("\n", 1)[-1])+1)
        self.tokens = iter(tokens + [eof])
        self.here = next(self.tokens)
        self.scope = {}

    def take(self, expected=None):
        token = self.here
        if not token.text or (expected is not None and token.text != expected):
            raise Invalid(token, "E_SYNTAX", exp=expected or "token", got=token.text or "EOF")
        self.here = next(self.tokens)
        return token

    def type_name(self):
        token = self.take()
        if token.text not in TYPES:
            raise Invalid(token, "E_TYPE_NAME", got=token.text)
        return token.text

    def name(self):
        token = self.take()
        if token.text in RESERVED or not re.fullmatch("[a-z][a-z0-9_]*", token.text):
            raise Invalid(token, "E_NAME", got=token.text)
        if token.text in self.scope:
            raise Invalid(token, "E_DUP", got=token.text)
        return token.text

    def expr(self, expected, literal=False, depth=0):
        token = self.take()
        word = token.text
        if depth > 64:
            raise Invalid(token, "E_DEPTH")
        if word in ("true", "false"):
            kind, code = "bool", str(int(word == "true"))
        elif re.fullmatch(r"0|-?[1-9][0-9]*", word):
            if len(word) > 11 or not -(2**31) <= int(word) < 2**31:
                raise Invalid(token, "E_RANGE")
            kind, code = "int", f"({word}LL)"
        elif literal:
            raise Invalid(token, "E_LITERAL", exp=expected, got=word)
        elif word == "?":
            raise Invalid(token, "E_HOLE", exp=expected, scope=dict(self.scope))
        elif word in self.scope:
            kind, code = self.scope[word], "v_" + word
        elif word == "if" or word in OPS:
            if word == "if":
                kind, inputs, fmt = expected, ("bool", expected, expected), "({} ? {} : {})"
            else:
                kind, inputs, fmt = OPS[word]
            if kind != expected:
                raise Invalid(token, "E_TYPE", exp=expected, got=kind)
            return fmt.format(*(self.expr(t, depth=depth+1) for t in inputs))
        else:
            raise Invalid(token, "E_UNKNOWN", got=word, exp=expected)
        if kind != expected:
            raise Invalid(token, "E_TYPE", exp=expected, got=kind)
        return code

    def build(self):
        self.take("fn")
        result = self.type_name()
        self.name()
        previous = None
        while self.here.text in TYPES:
            if self.here.text == previous:
                raise Invalid(self.here, "E_REPEAT_TYPE", got=previous)
            kind = self.type_name()
            self.scope[self.name()] = kind
            while self.here.text and self.here.text not in TYPES | {"in", "let", "return"}:
                self.scope[self.name()] = kind
            previous = kind
        params = dict(self.scope)
        signature = ", ".join("int64_t v_" + p for p in params) or "void"
        body = [f"static int64_t run({signature}) {{"]
        if self.here.text == "in":
            line = self.take().line
            body.append(f'if (!({self.expr("bool")})) fail("E_IN", {line});')
        while self.here.text == "let":
            self.take()
            kind, name = self.type_name(), self.name()
            body.append(f"const int64_t v_{name} = {self.expr(kind)};")
            self.scope[name] = kind
        self.take("return")
        body.append(f"const int64_t v_result = {self.expr(result)};")
        self.scope["result"] = result
        if self.here.text == "out":
            line = self.take().line
            body.append(f'if (!({self.expr("bool")})) fail("E_OUT", {line});')
        body.extend(["return v_result;", "}", "int main(int argc, char **argv) {",
                     'if (argc == 2 && !strcmp(argv[1], "--test")) {'])
        count = 0
        while self.here.text:
            line = self.take("test").line
            args = ", ".join(self.expr(t, literal=True) for t in params.values())
            value = self.expr(result, literal=True)
            body.append(f'check_test(run({args}), {value}, {int(result == "bool")}, {line});')
            count += 1
        body.extend([f'puts("OK {count}"); return 0;', "}",
                     f'if (argc != {len(params)+1}) fail("E_ARG", 0);'])
        args = ", ".join(f'read_arg(argv[{i}], {int(t == "bool")})'
                         for i, t in enumerate(params.values(), 1))
        body.append(f"int64_t answer = run({args});")
        body.append('puts(answer ? "true" : "false");' if result == "bool"
                    else r'printf("%" PRId64 "\n", answer);')
        body.append("return 0;\n}")
        return "\n".join(body)


def compile_native(source, path):
    code = Compiler(source).build()
    runtime = Path(__file__).with_name("runtime.h").read_text(encoding="utf-8")
    subprocess.run(["gcc", "-std=c11", "-O2", "-x", "c", "-", "-o", str(path)],
                   input=runtime + "\n" + code + "\n", text=True, check=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("-o", type=Path, help="Build an executable. Omit for validation only.")
    args = cli.parse_args()
    try:
        source = args.source.read_text(encoding="utf-8")
        if args.o is None:
            Compiler(source).build()
            print("OK")
        else:
            if args.o.resolve() == args.source.resolve():
                cli.error("Output must differ from source")
            compile_native(source, args.o)
    except Invalid as error:
        sys.exit(str(error))

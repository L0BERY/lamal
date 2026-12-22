"""Replay candidate byte prefixes for a single scalar expression, without a model."""
import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from lamal.diagnostics import Diagnostic
from lamal.editor import contexts, fill
from lamal.modules import Session
from lamal.ops import ARITHMETIC, EQUALITY, FORMS, LOGICAL, ORDER


OPS = ARITHMETIC | EQUALITY | LOGICAL | ORDER | {"if"}
NUMBER = re.compile(r"0|-?[1-9][0-9]*")


class Probe:
    """Complete unfinished operands with holes and ask the normal checker for constraints."""
    def __init__(self, source):
        self.session = Session()
        self.project = self.session.analyze("probe.la", raw=source.encode(), partial=True)
        context, = contexts(self.project)
        self.calls = context["calls"]
        self.atoms = set(context["diagnostic"]["scope"]) | {"true", "false"}
        self.slot = self.project.holes[0].span

    def accepts(self, data):
        # End of generation always requires a checked, complete expression.
        try:
            fill(self.session, self.project, {0: data})
            return True
        except Diagnostic:
            return False

    def consume(self, pending, word):
        if not pending:
            return False
        role = pending.pop()
        if role == ")":
            return word == ")"
        if role == "function":
            if word not in self.calls:
                return False
            pending.extend([")"] + ["expr"] * len(self.calls[word][0]))
        elif word == "(":
            pending.append("function")
        elif word in OPS:
            pending.extend(["expr"] * len(FORMS[word]))
        elif word not in self.atoms and not NUMBER.fullmatch(word):
            return False
        return True

    def potential(self, prefix, typed=True):
        # In 0.2 all legal fill tokens are ASCII. Never replace a partial
        # multi-byte character by the Unicode replacement character.
        try:
            text = prefix.decode("ascii")
        except UnicodeDecodeError:
            return False
        if not re.fullmatch(r"[a-z0-9_().<>=!+* \n\t-]*", text.replace("\r\n", "\n").rstrip("\r")):
            return False
        words = re.findall(r"[()]|[^ \n\r\t()]+", text)
        fragment = ""
        if words and text[-1] not in "() \n\r\t":
            fragment = words.pop()
        pending = ["expr"]
        for atom in words:
            if not self.consume(pending, atom):
                return False
        if pending and pending[-1] == "function":
            candidates = self.calls
        elif fragment:
            candidates = OPS | self.atoms
            if fragment == "-":
                candidates.add("-1")
            if NUMBER.fullmatch(fragment):
                candidates.add(fragment)
        else:
            candidates = [""]
        for word in candidates:
            if not word.startswith(fragment):
                continue
            stack = pending.copy()
            if word and not self.consume(stack, word):
                continue
            completion = words + ([word] if word else [])
            completion.extend("?" if r == "expr" else ")" for r in reversed(stack))
            if not typed:
                return True
            raw = self.project.root.source.raw
            patched = raw[:self.slot.start] + " ".join(completion).encode() + raw[self.slot.end:]
            try:
                self.session.analyze(self.project.root.path, raw=patched, partial=True,
                                     snapshot=self.project)
                return True
            except Diagnostic:
                pass
        return False


EXPRESSIONS = [
    "x", "true", "-12", "flag", "<= x 12", "if flag x 0", "== true flag",
    "(twice x)", "(twice (twice 9))", "if (positive x) x -1",
    "(positive -3)", "and flag (positive x)", "== (twice x) 6", "div 4 0",
    "+ x true", "and 1 flag", "if x x 1", "if flag 1 false", "== 0 true",
    "(twice flag)", "(positive true)", "unknown", "+ x", "(twice x x)",
    "x test 0 1", "(twice)", "-0", "2147483648", "(positive", "not not flag",
]


def experiment(split):
    stats = {"accepted": 0, "rejected": 0, "syntax": 0, "typed": 0,
             "syntax_suffix": 0, "typed_suffix": 0}
    for ret in ("int", "bool"):
        source = ("fn int twice int a return + a a fn bool positive int n return > n 0 "
                  f"fn {ret} main int x bool flag return ?")
        probe = Probe(source)
        for text in EXPRESSIONS:
            raw = text.encode("ascii")
            valid = probe.accepts(raw)
            stats["accepted" if valid else "rejected"] += 1
            pieces = split(text)
            if b"".join(pieces) != raw:
                raise ValueError("lossy tokenizer")
            for key in ("syntax", "typed"):
                prefix = b""
                for i, piece in enumerate(pieces, 1):
                    prefix += piece
                    if probe.potential(prefix, typed=key == "typed"):
                        continue
                    if valid:
                        raise AssertionError((text, ret, key, prefix))
                    if i < len(pieces):
                        stats[key] += 1
                        stats[key + "_suffix"] += len(pieces) - i
                    break
    return stats


def byte_split(text):
    return [bytes([byte]) for byte in text.encode()]


def arguments(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--encoding", help="Optional tiktoken encoding, for example o200k_base")
    return cli.parse_args(argv)


if __name__ == "__main__":
    args = arguments()
    split = byte_split
    if args.encoding:
        import tiktoken
        enc = tiktoken.get_encoding(args.encoding)
        split = lambda s: [enc.decode_single_token_bytes(t) for t in enc.encode_ordinary(s)]
    print(json.dumps(experiment(split)))

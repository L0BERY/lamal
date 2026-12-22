"""Count standalone source strings. Measure spelling, notation and shared types separately."""
import argparse
from pathlib import Path

from probe import Compiler, OPS

# Same names and calculations. Python uses a chained comparison for inside.
# These snippets compare notation only, on small values without overflow.
# No contracts, includes, tests, safety checks or trailing newlines are counted.
# name, return type, parameters, prefix, compact C, compact Python
CASES = [
    ("add", "int", "x y", "+ x y", "x+y", "x+y"),
    ("square", "int", "x", "* x x", "x*x", "x*x"),
    ("linear", "int", "a x b", "+ * a x b", "a*x+b", "a*x+b"),
    ("delta", "int", "x y", "* - x y - x y", "(x-y)*(x-y)", "(x-y)*(x-y)"),
    ("dot", "int", "a b x y", "+ * a x * b y", "a*x+b*y", "a*x+b*y"),
    ("positive", "bool", "x", "> x 0", "x>0", "x>0"),
    ("equal", "bool", "x y", "== x y", "x==y", "x==y"),
    ("inside", "bool", "x lo hi", "and <= lo x <= x hi", "lo<=x&&x<=hi", "lo<=x<=hi"),
    ("outside", "bool", "x lo hi", "or < x lo > x hi", "x<lo||x>hi", "x<lo or x>hi"),
    ("larger", "int", "x y", "if > x y x y", "x>y?x:y", "x if x>y else y"),
    ("sign", "int", "x", "if < x 0 -1 if > x 0 1 0", "x<0?-1:x>0?1:0",
     "-1 if x<0 else 1 if x>0 else 0"),
    ("clamp", "int", "x lo hi", "if < x lo lo if > x hi hi x", "x<lo?lo:x>hi?hi:x",
     "lo if x<lo else hi if x>hi else x"),
]


def postfix(expr):
    tokens = iter(expr.split())

    def visit():
        op = next(tokens)
        arity = 3 if op == "if" else len(OPS[op][1]) if op in OPS else 0
        return " ".join([visit() for _ in range(arity)] + [op])

    return visit()


def variants(name, kind, params, expr, c, py):
    names = params.split()
    args = " ".join("int " + n for n in names)
    head = f"fn {kind} {name} {args} return "
    source = head + expr
    grouped = f"fn {kind} {name} int {params} return {expr}"
    Compiler(grouped).build()
    short = {"fn": "f", "int": "i", "bool": "b", "return": "r", "if": "?", "and": "&", "or": "|"}
    return {
        "C": f"{kind} {name}(" + ",".join("int " + n for n in names) + "){return " + c + ";}",
        "Python+types": f"def {name}(" + ",".join(n + ":int" for n in names) + f")->{kind}:return {py}",
        "Python": f"def {name}(" + ",".join(names) + f"):return {py}",
        "prefix": source,
        "short": " ".join(short.get(t, t) for t in source.split()),
        "postfix": head + postfix(expr),
        "group": grouped,
        "C expr": c,
        "prefix expr": expr,
    }


def main():
    import tiktoken
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--show", action="store_true", help="Print source strings")
    cli.add_argument("--tokenizer", type=Path, help="Also measure a local Hugging Face tokenizer.json")
    args = cli.parse_args()
    programs = [variants(*case) for case in CASES]
    if args.show:
        for program in programs:
            for label, code in program.items():
                print(f"{label:<14}{code}")
            print()
    print("tiktoken", tiktoken.__version__, "functions", len(programs))
    for name in ("o200k_base", "cl100k_base", "p50k_base"):
        enc = tiktoken.get_encoding(name)
        report(programs, name, lambda text: len(enc.encode_ordinary(text)))
    if args.tokenizer:
        import tokenizers
        tok = tokenizers.Tokenizer.from_file(str(args.tokenizer))
        report(programs, f"{args.tokenizer.name} (tokenizers {tokenizers.__version__})",
               lambda text: len(tok.encode(text, add_special_tokens=False).ids))


def report(programs, name, size):
    clamp = Path(__file__).with_name("clamp.la").read_text().strip()
    print("\n" + name)
    for label in programs[0]:
        counts = [size(p[label]) for p in programs]
        print(f"{label:<14}{sum(counts):4}   {counts}")
    print("clamp.la", size(clamp), "without tests", size(clamp.split("\ntest")[0]))
    print("clamp body", size(CASES[-1][3]), "with min/max", size("min hi max lo x"))
    for word in (" return", " r", " int", " i", " i32", " if", " ?"):
        print(repr(word), size(word), end="  ")
    print()


if __name__ == "__main__":
    main()

"""Check the draft and optionally run a lamal compiler against versioned fixtures."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from jsonschema import Draft202012Validator
from lark import Lark, UnexpectedCharacters, UnexpectedInput

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "spec"
GRAMMAR = Lark.open(str(SPEC / "language.lark"), parser="lalr", lexer="basic",
                    keep_all_tokens=True)
KEYWORDS = {t.pattern.value for t in GRAMMAR.terminals
            if t.pattern.type == "str" and t.pattern.value.isidentifier()}
RELEASES = ("0.1", "0.2", "0.3", "0.4", "0.5", "1.0")
SCHEMA = json.loads((SPEC / "diagnostic.schema.json").read_text(encoding="utf-8"))
Draft202012Validator.check_schema(SCHEMA)
DIAGNOSTIC = Draft202012Validator(SCHEMA)
CODES = {code: item["properties"]["phase"]["const"]
         for item in SCHEMA["oneOf"] for code in item["properties"]["code"]["enum"]}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def syntax(text):
    """Check the lexical boundaries outside Lark, then the context-free grammar."""
    text = text.replace("\r\n", "\n")
    if text.startswith("\ufeff"):
        return "E_UTF8"
    if "\r" in text or "\x00" in text:
        return "E_LEX"
    last = None
    try:
        for token in GRAMMAR.lex(text):
            if (last and last.end_pos == token.start_pos
                    and last not in "()[]" and token not in "()[]"):
                return "E_LEX"
            if token.type in {"QNAME", "QCLASS"} and KEYWORDS.intersection(token.split(".")):
                return "E_LEX"
            last = token
        GRAMMAR.parse(text)
    except UnexpectedCharacters:
        return "E_LEX"
    except UnexpectedInput:
        return "E_SYNTAX"
    return None


def check_docs():
    count = Counter()
    compact, full = [], []
    paths = sorted((ROOT / "docs").glob("*.md"))
    if (ROOT / "README.md").exists():
        paths.append(ROOT / "README.md")
    for path in paths:
        text = path.read_text(encoding="utf-8")
        for fmt, block in re.findall(r"^```(\w*)\n(.*?)^```$", text, re.M | re.S):
            if fmt == "lamal":
                require(syntax(block) is None, f"{path}: {block}")
            if fmt == "json":
                obj = json.loads(block)
                if isinstance(obj, list):
                    compact.append(obj)
                elif "code" in obj:
                    DIAGNOSTIC.validate(obj)
                    full.append(obj)
            count[fmt] += 1
        for line in text.splitlines():
            require(line.startswith("```") or line.count("`") % 2 == 0, f"{path}: {line}")
        for link in re.findall(r"\]\(([^)]+)\)", text):
            if not link.startswith(("https://", "#")):
                require((path.parent / link.split("#")[0]).exists(), f"{path}: {link}")
    expected = []
    for d in full:
        got = d.get("got")
        if d["code"] == "E_HOLE":
            got = [d["hole"], d["scope"], d.get("related", [])]
        expected.append([d["code"], d["file"], d["start"], d["end"], d.get("exp"), got])
    require(compact == expected, "Compact diagnostics differ from their full forms")
    return count


def check_examples():
    paths = sorted((ROOT / "examples").rglob("*.la")) + [ROOT / "experiment" / "clamp.la"]
    for path in paths:
        require(syntax(path.read_text(encoding="utf-8")) is None, str(path))
    return len(paths)


def check_cases(cases):
    seen = set()
    for case in cases:
        key, phase = case["id"], case["phase"]
        require(key not in seen, key)
        seen.add(key)
        require(case.get("since") in RELEASES, key)
        require(("error" in case) != ("value" in case), key)
        if "error" in case:
            require(CODES.get(case["error"]) == phase, key)
        require(phase == "run" or "error" in case, key)
        require((phase == "run") == ("args" in case), key)
        expected = case["error"] if phase in ("lex", "parse") else None
        actual = syntax(case["source"])
        require(expected == actual, f"{key}: expected syntax {expected}, got {actual}")


def run_core():
    with tempfile.TemporaryDirectory() as work:
        binary = Path(work) / "probe"
        for path in sorted((ROOT / "examples" / "core").glob("*.la")):
            subprocess.run([sys.executable, ROOT / "experiment" / "probe.py", path, "-o", binary],
                           check=True, timeout=30)
            result = subprocess.run([binary, "--test"], check=True, capture_output=True,
                                    text=True, timeout=10)
            count = len(list(GRAMMAR.parse(path.read_text(encoding="utf-8")).find_data("test")))
            require(count and result.stdout.strip() == f"OK {count}", path.name)
            print(f"{path.name}: {result.stdout.strip()}")


def invoke(cmd, expected, data=None):
    proc = subprocess.run(cmd, input=data, capture_output=True, timeout=30)
    require(proc.returncode == expected, f"{cmd}: {proc.returncode} {proc.stderr!r}")
    if expected:
        require(not proc.stdout, f"{cmd}: output on failure")
        info = json.loads(proc.stderr)
        DIAGNOSTIC.validate(info)
        require(info["start"] <= info["end"], info)
        return info
    require(not proc.stderr, f"{cmd}: unexpected stderr")
    return proc.stdout


def run_cases(compiler, cases):
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "fixture.la"
        exe = Path(work) / "app"
        for c in cases:
            path.write_bytes(c["source"].encode("utf-8"))
            if c["phase"] != "run":
                info = invoke([compiler, "check", path], 1)
                require(info["code"] == c["error"], (c["id"], info))
                continue
            data = (json.dumps(c["args"], ensure_ascii=False) + "\n").encode()
            results = []
            for opt in ("-O0", "-O2"):
                invoke([compiler, "build", path, "--entry", "f", opt, "-o", exe], 0)
                if "error" in c:
                    info = invoke([exe], 3, data)
                    require(info["code"] == c["error"], (c["id"], info))
                    results.append(info)
                else:
                    value = invoke([exe], 0, data)
                    canon = json.dumps(c["value"], ensure_ascii=False, separators=(",", ":"))
                    require(value == (canon + "\n").encode(), (c["id"], value))
                    results.append(value)
            require(results[0] == results[1], c["id"])
    print(f"compiler: {len(cases)} cases passed")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--core", action="store_true", help="Compile compatible examples with probe.py")
    cli.add_argument("--compiler", type=Path, help="Run fixtures for the selected release")
    cli.add_argument("--release", choices=RELEASES, default="0.5")
    args = cli.parse_args()
    cases = json.loads((SPEC / "cases.json").read_text(encoding="utf-8"))
    check_cases(cases)
    files = check_examples()
    docs = check_docs()
    print(f"syntax: {files} files, {docs['lamal']} snippets, {len(cases)} fixtures")
    print(f"protocol: {docs['json']} JSON snippets, {len(CODES)} diagnostic codes")
    if args.core:
        run_core()
    if args.compiler:
        run_cases(args.compiler.resolve(), [c for c in cases if c["since"] <= args.release])
    else:
        print("No --compiler specified. Fixture execution skipped.")

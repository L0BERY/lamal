"""Cross-check composite proofs against every vector in a small finite domain."""
from collections import Counter
from itertools import product
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from lamal.diagnostics import Diagnostic
from lamal.modules import Session
from lamal.reference import execute
from lamal.verify import verify_function

SOURCE = """
fn int widen range -2 2 x return wide x
fn int inc int a return + 1 a
fn int dec int a return - a 1
fn bool sign int a return > a 0
fn int diff int a b return - a b
fn int main vec range -2 2 raw
in <= len raw 3
let vec int xs map widen raw
return {expression}
out {post}
"""


def main():
    domain = [[list(xs)] for n in range(4) for xs in product(range(-2, 3), repeat=n)]
    counts = Counter()
    vectors = ("xs", "filter sign xs", "map inc xs", "sort xs", "sort map dec xs",
               "map inc filter sign xs")
    consumers = ("sum {}", "fold diff 0 {}", "match find sign {} some int n n none 0",
                 "match at {} 1 some int v v none 1", "len {}")
    contracts = (">= result -10", "> result 0", "<= result 3", "== result len raw")
    for vector, consumer, post in product(vectors, consumers, contracts):
        text = SOURCE.format(expression=consumer.format(vector), post=post)
        project = Session().analyze("composite.la", raw=text.encode())
        root = project.entry("main")
        expected = "proved"
        for args in domain:
            try:
                execute(root, args, project.functions)
            except Diagnostic as exc:
                if exc.code != "E_OUT":
                    raise
                expected = "counterexample"
        result = verify_function(root, project.functions)
        if result.status != expected:
            raise AssertionError((text, expected, result.summary(root.qualified)))
        counts[result.status] += 1
    print(f"Composite proofs: {sum(counts.values())} functions, {len(domain)} inputs each, {dict(counts)}")


if __name__ == "__main__":
    main()

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
P = ROOT / "bin/p"

from p.source import SourceFile
from p.parser import parse
from p.check import check


def tree(source):
    raw = source.encode() if isinstance(source, str) else source
    return parse(SourceFile("fixture.p", raw))


def program(source):
    return check(tree(source))

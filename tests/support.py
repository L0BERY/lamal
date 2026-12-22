from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
P = ROOT / "bin/lamal"

from lamal.source import SourceFile
from lamal.parser import parse
from lamal.check import check


def tree(source):
    raw = source.encode() if isinstance(source, str) else source
    return parse(SourceFile("fixture.la", raw))


def program(source):
    return check(tree(source))

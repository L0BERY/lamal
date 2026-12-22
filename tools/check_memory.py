"""Exercise native ownership on successful calls, failed tests and partial allocations."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from lamal.backend.c11 import emit_graph, layout
from lamal.ir.lower import lower_project
from lamal.ir.optimize import optimize
from lamal.modules import Session

SOURCE = """
type Row str label vec int data
fn int identity int x return x
fn str suffix str x return concat x "!"
fn str transform Row r
in != field label r "in"
let vec int xs sort map identity field data r
assert != field label r "assert"
let int total sum xs
let int q div 1 len xs
let str s repeat suffix total field label r
return if == s "depth" (transform r) s
out != result "out"

fn bool keep str s return != s ""
fn vec str main vec Row rows
let vec str names filter keep map transform rows
let opt array 2 str fixed fix 2 names
let vec str copy match fixed some array 2 str a to_vec a none names
let opt str first_name find keep copy
let vec pair str str pairs zip names copy
assert == len pairs len names
return push copy match first_name some str s s none "empty"
test [vec Row (Row "A" [vec int 1])] [vec str "A!" "A!"]
test [vec Row] [vec str "wrong"]
test [vec Row] [vec str "unreachable"]
"""

# Only instrument allocations made explicitly by the emitted code. Fail exactly
# one request, then let all subsequent cleanup and diagnostic code run normally.
FAULTS = r"""
#include <stdlib.h>
static int fail_now(void) {
    static long count;
    const char *target = getenv("P_FAIL_AT");
    return target && ++count == atol(target);
}
#define malloc(n) (fail_now() ? NULL : malloc(n))
#define calloc(n,s) (fail_now() ? NULL : calloc(n,s))
#define realloc(p,n) (fail_now() ? NULL : realloc(p,n))
"""

# A length-only sentinel tests the guard before allocating/touching two billion
# elements. No actual user input or native memory limit has to be changed.
SIZE_CHECK = r"""
#undef main
int main(void) {
    Value xs = object(VECTOR_TYPE);
    if (!xs.obj) return 1;
    xs.obj->len = INT32_MAX;
    Outcome result = compute(0, &xs);
    release(xs);
    release(result.value);
    return !result.code || strcmp(result.code, "E_SIZE");
}
"""


def compile_native(exe, code):
    subprocess.run(["gcc", "-std=c11", "-pedantic-errors", "-g", "-O1", "-fno-omit-frame-pointer",
                    "-fsanitize=address,undefined,float-cast-overflow", "-no-pie", "-x", "c", "-", "-o", exe],
                   input=code.encode(), check=True, timeout=60)


def run(exe, data=b"", fail_at=0):
    env = dict(os.environ, ASAN_OPTIONS="detect_leaks=1:halt_on_error=1",
               UBSAN_OPTIONS="halt_on_error=1", P_FAIL_AT=str(fail_at))
    proc = subprocess.run([exe], input=data, capture_output=True, timeout=15, env=env)
    if proc.returncode not in (0, 2, 3, 70) or (not proc.returncode and proc.stderr):
        raise AssertionError((proc.returncode, fail_at, proc.stderr))
    if proc.returncode in (3, 70) and proc.stdout:
        raise AssertionError(proc.stdout)
    code = json.loads(proc.stderr)["code"] if proc.returncode else None
    return proc.returncode, code, proc.stdout


def require(result, status, code, expected=None):
    if result[:2] != (status, code) or (expected is not None and json.loads(result[2]) != expected):
        raise AssertionError((result, status, code, expected))


def allocation_failures(exe, data, expected):
    for i in range(1, 1000):
        result = run(exe, data, i)
        if result[0] != 70:
            require(result, *expected)
            return i - 1
        require(result, 70, "E_RESOURCE")
    raise AssertionError("allocation sweep did not finish")


def check(work, fast):
    path = work / "memory.la"
    exe = work / "native"
    session = Session()
    project = session.analyze(path, raw=SOURCE.encode())
    graph = lower_project(project)
    if fast:
        graph = optimize(graph)
    compile_native(exe, FAULTS + emit_graph(graph, "memory.main", fast=fast))
    first = {"label": "я🙂" * 10, "data": [1, 1, -1, 0, 0]}
    for label, numbers, error in [
        ("in", [0], "E_IN"), ("assert", [0], "E_ASSERT"), ("out", [0], "E_OUT"),
        ("overflow", [1, 2147483647], "E_OVERFLOW"), ("empty", [], "E_DIV_ZERO"),
        ("count", [-1], "E_COUNT"), ("depth", [0], "E_CALL_DEPTH"),
    ]:
        require(run(exe, json.dumps([[first, {"label": label, "data": numbers}]]).encode()), 3, error)
    for partial in [b'{"data":[1,', b'{"label":"x","label":"y"}', b'{"label":"\\ud83d"',
                    b'{"label":"x","data":[true]}', b'{"label":"x","data":[1]}]']:
        data = b"[[" + json.dumps(first).encode() + b"," + partial
        require(run(exe, data), 3, "E_INPUT")
    data = json.dumps([[first, {"data": [0], "label": "B"}]]).encode()
    a = first["label"] + "!"
    count = allocation_failures(exe, data, (0, None, [a, "B", a]))

    # Validate cleanup while buffering a reordered field and building its error path.
    invalid = json.dumps([[{"data": [0] * 20 + [True], "label": "B"}]]).encode()
    count += allocation_failures(exe, invalid, (3, "E_INPUT"))

    tests = [(name, test) for name, f in project.functions.items() for test in f.tests]
    compile_native(exe, FAULTS + emit_graph(graph, tests=tests, fast=fast))
    count += allocation_failures(exe, b"", (2, "E_TEST", {"passed": 1, "failed": 1}))

    for expression in ("push xs 1", "concat xs xs"):
        src = f"fn vec int main vec int xs return {expression}"
        graph = lower_project(session.analyze(path, raw=src.encode()))
        if fast:
            graph = optimize(graph)
        code = emit_graph(graph, "memory.main", fast=fast)
        types, _ = layout(graph)
        vector_type = types[graph["memory.main"].inputs[0]]
        compile_native(exe, f"#define VECTOR_TYPE {vector_type}\n#define main native_main\n" + code + SIZE_CHECK)
        require(run(exe), 0, None)
    if fast:
        src = "fn vec int main vec int xs return sort concat xs push xs 0"
        graph = optimize(lower_project(session.analyze(path, raw=src.encode())))
        compile_native(exe, FAULTS + emit_graph(graph, "memory.main", fast=True))
        for xs in ([8, -1] * 100, [-2147483648, 2147483647] * 100):
            count += allocation_failures(exe, json.dumps([xs]).encode(),
                                         (0, None, sorted(xs + xs + [0])))
    if not count:
        raise AssertionError("fault injection was inactive")
    # Exercise arithmetic that would be undefined with unchecked C operators.
    numeric = """
        fn i64 quotient i64 a b return div a b
        test i64 -9223372036854775808 i64 -1 fails E_OVERFLOW
        fn i64 remainder i64 a b return mod a b
        test i64 -9223372036854775808 i64 -1 i64 0
        fn i64 total vec i64 xs return sum xs
        test [vec i64 i64 9223372036854775807 i64 1] fails E_OVERFLOW
        fn u64 product u64 a b return * a b
        test u64 18446744073709551615 u64 2 fails E_OVERFLOW
        fn u8 narrow i64 n return u8 n
        test i64 -1 fails E_OVERFLOW
    """
    project = session.analyze(path, raw=numeric.encode())
    graph = lower_project(project)
    if fast:
        graph = optimize(graph)
    tests = [(name, test) for name, f in project.functions.items() for test in f.tests]
    compile_native(exe, emit_graph(graph, tests=tests, fast=fast))
    require(run(exe), 0, None, {"passed": 5, "failed": 0})

    binary = """
        fn pair bytes u64 main bytes xs f64 n
        let bytes data push concat bytes "00ff" xs u8 128
        assert == at data 0 some u8 0
        assert == bytes to_vec data data
        return pair data u64 n
    """
    graph = lower_project(session.analyze(path, raw=binary.encode()))
    if fast:
        graph = optimize(graph)
    compile_native(exe, FAULTS + emit_graph(graph, "memory.main", fast=fast))
    data = b"[[0,1,2,3,255],1." + b"0"*128 + b"]"
    count += allocation_failures(exe, data, (0, None, [[0, 255, 0, 1, 2, 3, 255, 128], 1]))
    count += allocation_failures(exe, b"[[0,255,256],1.0]", (3, "E_INPUT"))
    require(run(exe, b"[[],18446744073709551616.0]"), 3, "E_OVERFLOW")
    require(run(exe, b"[[],-0.5]"), 0, None, [[0, 255, 128], 0])

    collections = """
        enum State busy free
        fn [tuple set str opt str] main dict State str d
        let set str names [set str "a" "b" "a"]
        let dict State str next put remove d (State free) (State busy) "new"
        return [tuple insert remove names "a" "c" lookup next (State busy)]
    """
    graph = lower_project(session.analyze(path, raw=collections.encode()))
    if fast:
        graph = optimize(graph)
    compile_native(exe, FAULTS + emit_graph(graph, "memory.main", fast=fast))
    count += allocation_failures(exe, b'[[["free","x"],["busy","y"]]]',
                                 (0, None, [["b", "c"], {"some": "new"}]))
    for bad in (b'[[["busy","x"],["busy","y"]]]', b'[[["invalid","x"]]]'):
        count += allocation_failures(exe, bad, (3, "E_INPUT"))
    print(f"ASan/LSan/UBSan passed (optimized={fast}). All 8 runtime errors, E_INPUT, E_TEST, {count} allocation failures.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        for fast in (False, True):
            check(Path(work), fast)

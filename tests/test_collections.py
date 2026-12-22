"""Cross-check packed storage, loop fusion and error priority against the interpreter."""
import json
import random
import subprocess

from tests.test_modules import ProjectTest, cli
from lamal.backend.c11 import emit_graph
from lamal.ir.lower import lower_project
from lamal.ir.optimize import optimize


class NativeCollections(ProjectTest):
    def fused_count(self, project):
        graph = optimize(lower_project(project))
        code = emit_graph(graph, project.entry("main").qualified, fast=True)
        return code.count("/* fused collection loop */")

    def test_pipeline_failure_priority(self):
        path = self.write("stages", """
            fn int checked int x in != x -3 return x
            fn bool keep int x assert != x -2 return > x 0
            fn int main vec int xs return sum filter keep map checked xs
        """)
        big = [2147483647, 1]
        cases = [([[]], 0), ([[3, -1, 2]], 5), ([[-1]], 0)]
        cases.extend([([big], "E_OVERFLOW"), ([big + [-2]], "E_ASSERT"),
                      ([big + [-2, -3]], "E_IN"), ([[-2, -3]], "E_IN")])
        self.assertEqual(self.fused_count(self.compare(path, "main", cases)), 1)

    def test_fold_and_length(self):
        path = self.write("consumer", """
            fn int transform int x in != x 0 return x
            fn int step int a b assert > b 0 return + a b
            fn bool keep int x return > x 0
            fn int main vec int xs return fold step 1 map transform xs
            fn int size vec int xs return len filter keep map transform xs
        """)
        project = self.compare(path, "main", [([[]], 1), ([[2, 4]], 7),
                                              ([[-1]], "E_ASSERT"), ([[-1, 0]], "E_IN"),
                                              ([[2147483647, 0]], "E_IN")])
        self.assertEqual(self.fused_count(project), 2)
        self.compare(path, "size", [([[]], 0), ([[-1, 2, 3]], 2), ([[1, 0]], "E_IN")])

    def test_shared_results_and_call_depth(self):
        path = self.write("shared", """
            fn int id int x return x
            fn int main vec int xs bool b
            let vec int ys map id xs
            let int total sum ys
            return if b total len ys
            fn int deep vec int xs int n
            return if == n 0 sum map id xs (deep xs - n 1)
        """)
        project = self.compare(path, "main", [([[1, 2], True], 3), ([[1, 2], False], 2)])
        self.assertEqual(self.fused_count(project), 1)
        self.compare(path, "deep", [([[], 1023], 0), ([[1], 1023], "E_CALL_DEPTH"),
                                    ([[1], 1022], 1)])

    def test_packed_transfers(self):
        path = self.write("transport", """
            fn int id int x return x
            fn bool keep int x return > x 0
            fn pair vec int opt int main vec int xs
            let vec int ys concat filter keep map id xs push xs -1
            let vec pair int int pairs zip xs ys
            assert == len pairs len xs
            assert == ys concat filter keep xs push xs -1
            return pair ys find keep ys
            fn vec int fixed vec int xs
            return match fix 2 xs some array 2 int a to_vec a none [vec int]
        """)
        self.compare(path, "main", [([[]], [[-1], {"none": True}]),
                                    ([[-1, 3, 5]], [[3, 5, -1, 3, 5, -1], {"some": 3}])])
        self.compare(path, "fixed", [([[4, 7]], [4, 7]), ([[]], [])])

    def test_sort_signed_extremes_and_immutability(self):
        path = self.write("ordering", "fn pair vec int vec int main vec int xs return pair sort xs xs")
        rng = random.Random(505)
        edges = [-2147483648, -2147483647, -1, 0, 1, 2147483647]
        vectors = [[], [1], edges, [1] * 256, [2147483647, 2147483646] * 150,
                   [-2147483648, -2147483647] * 150, edges * 56,
                   [rng.randint(-2147483648, 2147483647) for _ in range(4096)]]
        self.compare(path, "main", [([v], [sorted(v), v]) for v in vectors])

    def test_large_json_and_invalid_integer_paths(self):
        path = self.write("read", "fn int main vec int xs return sum xs")
        output = self.directory / "run"
        cli("build", path, "-O2", "-o", output)
        prefix = b"[[" + b"0, " * 22000
        self.assertEqual(cli_data(output, prefix + b"-2147483648]]", 0), -2147483648)
        for token in (b"2147483648", b"-0", b"false", b'"3"'):
            error = cli_data(output, prefix + token + b"]]", 3)
            self.assertEqual((error["code"], error["path"]), ("E_INPUT", "/0/22000"))


def cli_data(output, data, status):
    run = subprocess.run([output], input=data, capture_output=True, timeout=5)
    if run.returncode != status:
        raise AssertionError((run.returncode, run.stderr))
    return json.loads(run.stderr if status else run.stdout)

"""Dictionaries, sets, enumerations and tuples across the compiler boundary."""
from dataclasses import replace
import json

from tests.test_modules import ProjectTest, cli
from lamal.diagnostics import Diagnostic
from lamal.editor import fill
from lamal.ir.lower import lower_project
from lamal.ir.verify import InvalidIR, verify
from lamal.reference import execute


class KeyedValues(ProjectTest):
    def test_dictionary_order_and_persistence(self):
        src = self.write("prices", """
            fn [tuple dict str int vec pair str int opt int bool] main dict str int d str k
            let dict str int next put d k 99
            assert == lookup next k some 99
            assert not has remove next k k
            return [tuple d to_vec next lookup d k has d k]
        """)
        d = [["a", 1], ["b", 2]]
        self.compare(src, "main", [
            ([d, "a"], [d, [["a", 99], ["b", 2]], {"some": 1}, True]),
            ([d, "c"], [d, [*d, ["c", 99]], {"none": True}, False]),
            ([[], ""], [[], [["", 99]], {"none": True}, False]),
        ])

    def test_set_order_and_persistence(self):
        src = self.write("numbers", """
            fn [tuple set int vec int int] main set int xs int k
            let set int ys insert xs k
            let set int zs remove xs k
            assert has ys k
            assert not has zs k
            assert == remove zs k zs
            assert == insert zs k ys
            return [tuple xs to_vec insert zs k len ys]
        """)
        self.compare(src, "main", [
            ([[2, 1, 3], 2], [[2, 1, 3], [1, 3, 2], 3]),
            ([[2, 1], 0], [[2, 1], [2, 1, 0], 3]),
            ([[], 5], [[], [5], 1]),
        ])

    def test_nested_keys_and_duplicate_literals(self):
        src = self.write("nested", """
            fn dict set int str main
            let dict set int str d [dict set int str [set int 1 2] "a" [set int] "b" [set int 2 1] "c"]
            assert == lookup d [set int 1 1 2] some "c"
            assert == len d 2
            assert != d put d [set int] "a"
            assert == [set dict set int str d d] [set dict set int str d]
            return d
            test [dict set int str [set int] "b" [set int 1 2] "c"]
            fn set int eager return [set int 1 1 div 1 0] test fails E_DIV_ZERO
            fn dict int int strict return [dict int int 1 div 1 0 1 2] test fails E_DIV_ZERO
        """)
        self.compare(src, "main", [([], [[[2, 1], "c"], [[], "b"]])])
        for opt in ("-O0", "-O2"):
            self.assertEqual(json.loads(cli("test", src, opt).stdout)["passed"], 3)

    def test_json_and_duplicate_paths(self):
        src = self.write("input", """
            enum Flag off on
            type Row dict [tuple Flag int] set f32 entries
            fn Row main Row r return r
        """)
        valid = {"entries": [[["on", 2], [1.0, 0.0]], [["off", 2], []]]}
        cases = [([valid], valid)]
        for entries in ({}, [0], [[]], [[["on"], []]], [[["on", 2, 3], []]],
                        [[["ON", 1], []]], [[["off", True], []]], [[["on", 1], [0, -0.0]]],
                        [[["on", 1], [16777216, 16777217]]], [[["off", 0], [1]], [["off", 0], []]]):
            cases.append(([{"entries": entries}], "E_INPUT"))
        project = self.compare(src, "main", cases)
        for case, path in [(-1, "/0/entries/1"), (-2, "/0/entries/0/1/1")]:
            with self.assertRaises(Diagnostic) as ctx:
                execute(project.entry("main"), cases[case][0])
            self.assertEqual(ctx.exception.info["path"], path)

    def test_nominal_imports_projections_and_cache(self):
        colors = self.write("colors", "enum Color red green")
        src = self.write("paint", """
            use colors
            type Swatch [tuple colors.Color int] value
            fn bool main Swatch s
            return == nth 0 field value s (colors.Color green)
        """)
        project = self.compare(src, "main", [
            ([{"value": ["green", 1]}], True), ([{"value": ["red", 2]}], False),
            ([{"value": [1, 1]}], "E_INPUT"),
        ])
        self.assertEqual(project.units["colors"].interface()["enums"],
                         [{"name": "Color", "members": ["red", "green"]}])
        self.assertEqual(project.root.interface()["records"][0]["fields"],
                         [("value", "[tuple colors.Color int]")])
        self.error("use colors enum Color red green fn Color f return (colors.Color red)", "E_TYPE")
        colors.write_text("enum Color red blue")
        with self.assertRaises(Diagnostic) as ctx:
            self.session.analyze(src)
        self.assertEqual(ctx.exception.code, "E_FIELD")
        self.assertTrue(execute(project.entry("main"), [{"value": ["green", 1]}]))

    def test_holes_contracts_and_constants(self):
        src = self.write("draft", """
            enum State up down
            fn dict State [tuple int bool] main
            return put ? ? [tuple ? true]
            out == result [dict State [tuple int bool] (State up) [tuple 1 true]]
        """)
        project = self.session.analyze(src, partial=True)
        self.assertEqual([d.info["exp"] for d in project.holes],
                         ["dict State [tuple int bool]", "State", "int"])
        fixed = fill(self.session, project, {0: b"[dict State [tuple int bool]]",
                                             1: b"(State up)", 2: b"1"})
        self.assertEqual(fixed.root.interface()["functions"][0]["out"],
                         "== result [dict State [tuple int bool] (State up) [tuple 1 true]]")
        self.assertEqual(execute(fixed.entry("main"), []), [["up", [1, True]]])
        src.write_text("fn opt int main str k return lookup ? k")
        self.assertEqual(self.session.analyze(src, partial=True).holes[0].info["exp"], "dict str int")
        for expr, output, inferred in [
            ("if b ? [set int]", "int", "set int"),
            ("if b ? [dict str int]", "pair str int", "dict str int"),
            ("remove ? 1", "int", "set int"),
        ]:
            src.write_text(f"fn vec {output} main bool b return to_vec {expr}")
            self.assertEqual(self.session.analyze(src, partial=True).holes[0].info["exp"], inferred)

    def test_invalid_forms(self):
        for source, code in [
            ("enum E", "E_SYNTAX"), ("enum E x x", "E_DUP"), ("enum E a type E int n", "E_DUP"),
            ("enum E a fn E f return (E)", "E_ARITY"), ("enum E a fn E f return (E b)", "E_FIELD"),
            ("enum E a fn E f return (E 1)", "E_FIELD"),
            ("enum E a fn bool f E x return < x (E a)", "E_TYPE"),
            ("type Rec dict int [tuple bool set Rec] child", "E_TYPE_CYCLE"),
            ("fn int f return nth 1 [tuple 1]", "E_SYNTAX"),
            ("fn int f return nth -1 [tuple 1 2]", "E_RANGE"),
            ("fn int f return nth 0 pair 1 2", "E_TYPE"),
            ("fn [tuple int int] f return [tuple 1 2 3]", "E_TYPE"),
            ("fn [tuple int int] f return pair 1 2", "E_TYPE"),
            ("fn bool f return has [set str] 1", "E_TYPE"),
            ("fn set int f return [set int true]", "E_TYPE"),
            ("fn dict int int f return [dict int int 1]", "E_LENGTH"),
            ("fn dict int int f return [dict int int 1 false]", "E_TYPE"),
            ("fn dict int int f return put [dict int int] true 0", "E_TYPE"),
            ("fn dict int int f return insert [dict int int] 1", "E_TYPE"),
            ("fn opt int f return lookup [set int] 1", "E_TYPE"),
            ("fn set int f return remove [set int] true", "E_TYPE"),
            ("fn bool f return == remove ? 1 [dict str int]", "E_TYPE"),
            ("fn bool f return == remove ? 1 [set bool]", "E_TYPE"),
            ("fn bool f return has remove ? 1 true", "E_TYPE"),
            ("fn int f return sum [set int 1]", "E_TYPE"),
            ("fn set int f return [set int] test [set int + 1 2]", "E_LITERAL"),
            ("fn int f int n return n test [tuple 1 n] 1", "E_LITERAL"),
        ]:
            with self.subTest(source=source):
                self.error(source, code)

    def test_ir_rejects_mistyped_operations(self):
        src = self.write("bad", """
            enum Flag on off
            fn opt Flag main dict int Flag d
            let Flag x (Flag on)
            return lookup put d 1 x nth 0 [tuple 1 true]
        """)
        fn = lower_project(self.session.analyze(src))["bad.main"]
        rows = fn.blocks[0].instructions
        for op, change in [("const", {"literal": "missing"}), ("project", {"literal": 1}),
                           ("lookup", {"op": "has"}), ("put", {"failures": ()}),
                           ("tuple", {"op": "pair"})]:
            i = next(i for i, ins in enumerate(rows) if ins.op == op)
            original = rows[i]
            rows[i] = replace(original, **change)
            with self.subTest(op=op), self.assertRaises(InvalidIR):
                verify(fn)
            rows[i] = original

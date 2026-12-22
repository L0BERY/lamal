"""Dependency-first checking of immutable source snapshots within an editor session."""
from dataclasses import dataclass, replace
from pathlib import Path

from .check import bodies, signatures
from .declarations import Records
from .diagnostics import Diagnostic
from .parser import parse
from .source import SourceFile
from .syntax import Module, Node
from .types import Program, Signature, spelling


@dataclass(frozen=True)
class Unit:
    path: Path
    source: SourceFile
    tree: Module
    uses: dict[str, Node]
    exports: dict[str, Signature] | None = None
    records: Records | None = None
    imported_types: tuple = ()

    @property
    def name(self):
        return self.path.stem

    def interface(self):
        records = [{"name": spelling(r, self.name),
                    "fields": [(n, spelling(t, self.name)) for n, t in zip(r.fields, r.items)]}
                   for r in self.records.exported() if r.tag == "record"]
        enums = [{"name": spelling(r, self.name), "members": list(r.fields)}
                 for r in self.records.exported() if r.tag == "enum"]
        result = dict(v=1, module=self.name, uses=list(self.uses), records=records,
                      functions=[sig.public(self.name) for sig in self.exports.values()])
        if enums:
            result["enums"] = enums
        return result


@dataclass
class Project:
    root: Unit
    units: dict[str, Unit]
    functions: dict[str, Program]
    holes: tuple[Diagnostic, ...]

    def entry(self, name):
        target = self.functions.get(f"{self.root.name}.{name}")
        if target is None or name not in self.root.exports:
            span = self.root.tree.declarations[0].span
            raise Diagnostic("E_ENTRY", span, exp=name, got=list(self.root.exports))
        return target


class Session:
    """One cached snapshot per path. Reuse typed bodies only for identical interfaces."""
    def __init__(self):
        self._parsed = {}
        self._checked = {}
        self.hits = 0

    def _read(self, path, raw=None):
        data = path.read_bytes() if raw is None else raw
        cached = self._parsed.get(path)
        if cached and cached.source.raw == data:
            return cached
        source = SourceFile(path.name, data)
        tree = parse(source)
        imports = {}
        for node in tree.declarations:
            if node.tag == "use":
                ref = node.children[0]
                if ref.text in imports:
                    raise Diagnostic("E_DUP", ref.span, got=ref.text)
                imports[ref.text] = ref
        unit = Unit(path, source, tree, imports)
        self._parsed[path] = unit
        return unit

    def _load(self, root):
        # Iterative DFS keeps import depth independent of Python's recursion limit.
        active = {root.name}
        pending = [(root, iter(root.uses.items()))]
        ordered = {}
        while pending:
            unit, edges = pending[-1]
            edge = next(edges, None)
            if edge is None:
                pending.pop()
                active.remove(unit.name)
                ordered[unit.name] = unit
                continue
            name, ref = edge
            if name in active:
                raise Diagnostic("E_IMPORT_CYCLE", ref.span, got=name)
            if name in ordered:
                continue
            try:
                dependency = self._read(root.path.with_name(name + ".la"))
            except (FileNotFoundError, IsADirectoryError):
                raise Diagnostic("E_MODULE", ref.span, got=name) from None
            active.add(name)
            pending.append((dependency, iter(dependency.uses.items())))
        return ordered

    def analyze(self, path, *, partial=False, raw=None, snapshot=None):
        root = self._read(Path(path).absolute(), raw)
        if snapshot is None:
            units = self._load(root)
        else:
            # Editor patches cannot change the import graph or race dependency edits.
            if root.path != snapshot.root.path or tuple(root.uses) != tuple(snapshot.root.uses):
                raise Diagnostic("E_PATCH")
            units = {**snapshot.units, root.name: root}
        for unit in units.values():
            imported = {dep: units[dep].records for dep in unit.uses}
            shape = tuple((dep, records.exported()) for dep, records in imported.items())
            if unit.exports is None or shape != unit.imported_types:
                records = Records(unit.name, unit.tree, imported)
                # A previous Project may still be in use by the editor. Publish
                # a new unit only after the entire interface has been checked.
                updated = replace(unit, records=records, imported_types=shape,
                                  exports=signatures(unit.tree, records))
                units[unit.name] = updated
                if self._parsed.get(unit.path) is unit:
                    self._parsed[unit.path] = updated
        root = units[root.name]

        functions = {}
        incomplete = []
        root_holes = ()
        for name, unit in units.items():
            visible = {key: units[key].exports for key in (*unit.uses, name)}
            key = unit.imported_types, tuple((dep, tuple(visible[dep].values())) for dep in unit.uses)
            cached = self._checked.get(unit.path)
            if cached and cached[0] is unit and cached[1] == key:
                typed, holes = cached[2]
                self.hits += 1
            else:
                typed, holes = bodies(name, unit.tree, visible, unit.records)
                self._checked[unit.path] = (unit, key, (typed, holes))
            functions.update((f.qualified, f) for f in typed)
            if unit is root and partial:
                root_holes = holes
            elif holes:
                incomplete.extend(holes)
        if incomplete:
            raise incomplete[0]
        return Project(root, units, functions, root_holes)

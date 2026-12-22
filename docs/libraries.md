# Libraries in lamal

**Status** Local modules work in 0.4.0. The sections after the example describe a proposed package system. They do not add syntax or dependency resolution to this release.

## A library you can use today

A library can be a single file with functions, records, contracts and tests. [limits.la](../examples/library/limits.la) provides a checked clamp. [main.la](../examples/library/main.la) imports it directly.

```lamal
use limits

fn int main int percent
return (limits.clamp percent 0 100)
out and >= result 0 <= result 100
test -1 0
test 42 42
test 101 100
```

```sh
./bin/lamal interface examples/library/limits.la
./bin/lamal verify examples/library/main.la
./bin/lamal test examples/library/main.la -O2
printf '[135]\n' | ./bin/lamal run examples/library/main.la -O2
```

Both functions should be proved, all seven tests should pass and the result should be `100`. The loader finds `limits.la` next to the root file, independent of the working directory. Imports are explicit, cycles are rejected and a diamond dependency compiles once. The existing [module rules](language.md#3-modules-and-declarations) remain valid.

## Proposed package and module boundaries

The goal is to preserve short source expressions such as `(limits.clamp x 0 100)` even when a project uses versioned dependencies.

- A **module** is the unit of versioning. Its root contains `lamal.mod`, its canonical path, a minimum language version and its dependencies.
- A **package** is a directory of `.la` files in a module. Its identity is the module path plus its relative directory. Collect declarations across files in bytewise relative-path order. Diagnose duplicate declarations before checking bodies.
- A **binding** maps a local name such as `limits` to a package path. Keep `use limits` in the source and put the binding in the manifest. Each file must declare its direct imports. Two packages with the same final path component require distinct local bindings.
- Select package mode explicitly through a project manifest. Standalone files retain the adjacent-file rule. In package mode an ambiguous binding or a missing declared dependency is an error. Never silently substitute a nearby file for a locked package.

A possible manifest for a client project follows. This is a design example.

```toml
module = "example.org/orders"
language = "0.5"

[require]
"example.org/numeric" = "1.2.0"

[imports]
limits = "example.org/numeric/limits"
```

The proposed `example.org/numeric` module could contain `limits/clamp.la` and `limits/range.la` sharing one namespace. Two clients using different local aliases for that package must see the same nominal record type. Include the canonical path in record IDs, IR link names, diagnostic locations and cached signatures. Keep local aliases in source-facing suggestions.

## Public API and code generation

For the first package format, use an explicit export list per package. This preserves current identifier spelling. Standalone files continue to expose all declarations. Reject a public signature or contract that refers to a private type or function. Private implementation helpers remain available within the package.

Publish a deterministic interface containing exported names, record layouts, argument and result types, preconditions, postconditions, language version and required public imports. A model can request this interface without receiving library bodies or tests. The compiler must check substitutions against the same dependency snapshot. Changes to exported contracts invalidate dependent checks. Implementation changes invalidate native builds and proofs that inlined the body even when the interface is unchanged.

## Dependency selection and builds

1. An explicit dependency command would fetch or update modules. Select one version per canonical module path by taking the highest minimum requested across the graph. Use a distinct path suffix for incompatible major versions from v2 onward. Recompute the graph until selection is stable and reject cycles.
2. Write exact versions, source digests and transitive edges to `lamal.lock`. Keep source in an immutable local cache, with a vendored directory as an offline option. Confirm contents against the lock before use. Local development overrides should be explicit and excluded from published manifests.
3. `check`, `verify`, `build`, `test` and editor commands should read only the selected snapshot. Missing content should produce a diagnostic. Builds must never download code, execute package installation scripts or initialize mutable globals.
4. Type-check a package once per graph, then link reachable functions into a single executable. Preserve cross-package optimization of scalar calls, runtime contracts and logical call depth. Cache artifacts by source digest, dependency graph, compiler version, target and flags.
5. The initial proof implementation can inline available scalar bodies. A future interface-only proof needs independently checked evidence for exported contracts. Without that evidence it must report `unknown`.

## Acceptance tests for a future package release

Cover two-file packages, alias collisions, a diamond graph, incompatible major versions, cyclic imports, private names in public contracts, a stale lock, an offline rebuild and an edited dependency between `holes` and `fill`. Compare native results and first-error locations under both optimization levels. Measure clean and cached builds separately from executable speed.

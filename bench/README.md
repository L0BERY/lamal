# Code generation benchmark

[tasks.json](tasks.json) is frozen for version 0.1 before model measurements. These six tasks are separate from the compiler conformance corpus. They cover generation, expression filling, result prediction, and logic repair.

Provide only `task`, `prompt`, `goal`, and `inputs` when present. Keep `checks` and `expected` with the evaluator. Each `checks` pair contains arguments followed by the expected value or failure code. JSON comparison must distinguish `true` from `1`.

Blind evaluation requires additional private tasks. The [comparison methodology](../docs/compiler.md) is described in step 12.

## Version 0.2 prefix experiment

[prefix.py](prefix.py) replays 30 fixed expressions in two contexts expecting `int` or `bool`. The control result is obtained through normal `fill`. Of 60 variants, 15 passed full validation. This measures syntactic and type validity. For example, `div 4 0` is well typed but fails at runtime.

The first filter checks syntax, visible names, and arity. The second also substitutes holes for unfinished operands and checks type constraints. For partial tokens, it checks possible completions. An early rejection must occur strictly before the final piece. The experiment fails if it rejects any valid prefix in the corpus.

```sh
python3 bench/prefix.py
# Optional, when tiktoken is installed
python3 bench/prefix.py --encoding o200k_base
```

| Unit | Early rejection by syntax | With types | Remaining pieces after rejection, syntax / types |
|---|---|---|---|
| Byte | 6 of 45 | 39 of 45 | 28 / 259 |
| o200k_base token | 4 of 45 | 31 of 45 | 10 / 90 |

The second run used tiktoken 0.14.0. Remaining-piece counts sum the unread suffix lengths of invalid expressions. This is a replay of known answers in an ASCII scalar subset without comments. It does not measure model generation, retry cost, latency, or actual token savings.

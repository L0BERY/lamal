# Evaluating the language design

This directory contains an experiment with one pure function per file. The compiler checks types, emits C11, and invokes GCC. The resulting program runs without Python. This version has no calls to other functions, loops, arrays, strings, or floating-point numbers.

## Running on Ubuntu or WSL

From the project root, with Python 3 and GCC on PATH, run the following. The executable is placed in a temporary directory.

```sh
cd experiment
build=$(mktemp -d)
python3 probe.py clamp.la
python3 probe.py clamp.la -o "$build/clamp"
"$build/clamp" --test
"$build/clamp" 17 0 9
python3 -m unittest -v
```

The first Python command only checks the source. Built-in tests print `OK 4`, and the invocation with arguments returns `9`. Tests run separately. `in` and `out` are checked on every call.

## Prototype rules

```text
fn int clamp int x lo hi
in <= lo hi
return min hi max lo x
out and <= lo result <= result hi
test -2 0 9 0
test 5 0 9 5
test 15 0 9 9
test 4 3 3 3
```

- After `fn` come the result type, name, and parameter groups. Each group has one explicit type. In `int x lo hi`, all three parameters are integers. Adjacent groups of the same type are forbidden.
- Sections have a fixed order. The header may be followed by one `in`, any number of `let type name expression` bindings, a required `return`, one `out`, and any number of `test` declarations. Tests contain argument literals and the expected result. Newlines are equivalent to spaces.
- Names match `[a-z][a-z0-9_]*`. Reassignment is forbidden. `result` is visible in `out`. The program wrapper handles external I/O.
- Numeric operations `+ - * div min max` and comparisons `< > <= >= == !=` take two integers. `int` is a signed 32-bit integer. Division truncates toward zero. Overflow and division by zero produce `E_ARITH`.
- `bool` has literals `true false` and operations `and or not`. Both branches of `if condition a b` must have the same type. Only the selected branch is evaluated. `and` and `or` short-circuit. Expression nesting is limited to 64 levels.
- The compiler reports the first error as JSON on stderr. Lines and columns start at 1. Runtime errors without a source location use line 0.

## Helping a model repair code

Replace the expression in `return` with `?` in a copy of the file. The validator reports the expected type and visible variables. The file cannot be compiled until the hole is filled.

```json
{"code":"E_HOLE","line":3,"col":8,"exp":"int","scope":{"x":"int","lo":"int","hi":"int"}}
```

Freeze the signature, conditions, and tests externally, and ask the model to generate only `min hi max lo x`. If it writes `lo`, the range postcondition passes. The test on line 6 detects the error and returns `{"code":"E_TEST","line":6,"exp":5,"got":0}`. This postcondition is intentionally weak. There is no formal correctness proof.

## Measurements

The table sums tokens for 12 separately encoded single-line functions without a trailing newline. Names and computations are identical throughout. Library headers, contracts, overflow checks, and tests are excluded. C is assumed to have `bool` available. Python annotations are included only to compare type notation.

| Variant | o200k_base | cl100k_base | p50k_base | Qwen2.5-Coder |
|---|---:|---:|---:|---:|
| Compact C | 180 | 179 | 225 | 179 |
| Annotated Python | 192 | 191 | 274 | 191 |
| Unannotated Python | 153 | 152 | 184 | 152 |
| Prefix, type per parameter | 181 | 181 | 176 | 181 |
| Same with short keywords | 181 | 181 | 176 | 181 |
| Same operations in postfix notation | 181 | 181 | 176 | 181 |
| **Prefix, grouped parameter types** | **166** | **166** | **161** | **166** |

The compiler accepts the last form. Grouping is particularly effective because all parameters in the sample share a type. With `o200k_base`, expressions alone take 79 tokens in prefix notation and 66 in C. For `clamp` with `lo <= hi`, built-in `min` and `max` reduce the expression from 11 to 5 tokens. The full example with contracts and four tests uses 68 tokens.

`test_probe.py` compares the grouped compiled version, C, and both Python versions on all combinations of −2, 0, and 3 for each function, totaling 234 input sets. This checks examples. Model accuracy and speed were not measured.

### Reproducing the measurement

Run these commands from `experiment`. Packages are installed into a temporary directory. Network access is needed for dependencies and the initial vocabulary download. Compilation and tests do not require these packages.

```sh
envdir=$(mktemp -d)
python3 -m pip install --target "$envdir" tiktoken==0.14.0 tokenizers==0.22.2
curl -fsSL https://huggingface.co/Qwen/Qwen2.5-Coder-7B-Instruct/resolve/c03e6d358207e414f1eca0bb1891e29f1db0e242/tokenizer.json -o "$envdir/qwen.json"
PYTHONPATH="$envdir" python3 measure.py --show --tokenizer "$envdir/qwen.json"
```

For the three [tiktoken](https://github.com/openai/tiktoken) encodings, install only that package and run `measure.py` without flags. The fourth column uses the [Qwen2.5-Coder-7B-Instruct tokenizer](https://huggingface.co/Qwen/Qwen2.5-Coder-7B-Instruct/tree/c03e6d358207e414f1eca0bb1891e29f1db0e242), without model weights.

## Evaluating benefits for LLMs

1. Prepare independent hidden tests for computation, sequence processing, and repair. Freeze tasks before tuning syntax.
2. Compare C, Python, and the prototype in two modes. First, the model writes the entire function. Second, it fills only the body given a signature. Include language rules, hints, and validator responses in the cost.
3. Repeat each model/task run with the same attempt budget. Measure first-attempt accuracy, time, and total input and output tokens per solved task, including failed attempts in the numerator.
4. To evaluate comprehension, ask models to predict results on new inputs and identify deliberately introduced defects.

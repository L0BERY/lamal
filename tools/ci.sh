#!/usr/bin/env bash
# Run from any directory. Keep both the project and system Python clean.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONDONTWRITEBYTECODE=1
work=$(mktemp -d /tmp/lamal-ci.XXXXXXXX)
trap 'if [[ "$work" == /tmp/lamal-ci.???????? ]]; then rm -rf -- "$work"; fi' EXIT
if ! python3 -c 'import lark, jsonschema, z3' 2>/dev/null; then
    python3 -m pip install --disable-pip-version-check --target "$work/deps" -r tools/requirements.txt
    export PYTHONPATH="$work/deps${PYTHONPATH:+:$PYTHONPATH}"
fi
python3 -V
gcc --version | head -n 1
python3 - <<'PY'
from importlib.metadata import version
for package in ("lark", "jsonschema", "z3-solver"):
    print(package, version(package))
PY
./bin/lamal --version
./bin/lamal verify examples/core/clamp.la
./bin/lamal verify examples/library/main.la
./bin/lamal test examples/library/main.la -O2
./bin/lamal test examples/verification/statuses.la -O2
./bin/lamal verify examples/verification/composite.la
./bin/lamal test examples/verification/composite.la -O2
./bin/lamal verify examples/v1/precision.la
./bin/lamal verify examples/v1/catalog.la
for sample in bench/native/*.la bench/collections/*.la; do
    ./bin/lamal test "$sample" -O2
done
python3 -m unittest discover -s experiment -v
python3 tools/check_spec.py --core --compiler ./bin/lamal --release 0.5
python3 -m unittest discover -s tests -v
python3 tools/check_memory.py
python3 tools/check_proofs.py
./bin/lamal build examples/core/clamp.la --entry clamp -O2 -o "$work/clamp"
answer=$(printf '[17,0,9]\n' | env -i "$work/clamp")
test "$answer" = 9
printf 'Native smoke test passed. clamp(17,0,9) = %s\n' "$answer"
./bin/lamal build examples/modules/main.la -O2 -o "$work/modules"
test "$(printf '[8]\n' | env -i "$work/modules")" = 16
./bin/lamal build examples/v1/order.la -O2 -o "$work/order"
order=$(printf '%s\n' '[[{"price":9,"count":3},{"price":5,"count":1}],50]' | env -i "$work/order")
test "$order" = 18
printf 'Native smoke test passed. order = %s\n' "$order"
./bin/lamal fill examples/editor/choose.la --hole 0 <<< '> x y' > "$work/filled.la"
./bin/lamal test "$work/filled.la"
python3 bench/prefix.py

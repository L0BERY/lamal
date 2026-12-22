#!/usr/bin/env bash
# Run from any directory. Keep both the project and system Python clean.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONDONTWRITEBYTECODE=1
work=$(mktemp -d /tmp/p-ci.XXXXXXXX)
trap 'if [[ "$work" == /tmp/p-ci.???????? ]]; then rm -rf -- "$work"; fi' EXIT
if ! python3 -c 'import lark, jsonschema' 2>/dev/null; then
    python3 -m pip install --disable-pip-version-check --target "$work/deps" -r tools/requirements.txt
    export PYTHONPATH="$work/deps${PYTHONPATH:+:$PYTHONPATH}"
fi
python3 -V
gcc --version | head -n 1
python3 - <<'PY'
from importlib.metadata import version
for package in ("lark", "jsonschema"):
    print(package, version(package))
PY
./bin/p --version
python3 -m unittest discover -s experiment -v
python3 tools/check_spec.py --core --compiler ./bin/p --release 0.3
python3 -m unittest discover -s tests -v
python3 tools/check_memory.py
./bin/p build examples/core/clamp.p --entry clamp -O2 -o "$work/clamp"
answer=$(printf '[17,0,9]\n' | env -i "$work/clamp")
test "$answer" = 9
printf 'Native smoke test passed. clamp(17,0,9) = %s\n' "$answer"
./bin/p build examples/modules/main.p -O2 -o "$work/modules"
test "$(printf '[8]\n' | env -i "$work/modules")" = 16
./bin/p build examples/v1/order.p -O2 -o "$work/order"
order=$(printf '%s\n' '[[{"price":9,"count":3},{"price":5,"count":1}],50]' | env -i "$work/order")
test "$order" = 18
printf 'Native smoke test passed. order = %s\n' "$order"
./bin/p fill examples/editor/choose.p --hole 0 <<< '> x y' > "$work/filled.p"
./bin/p test "$work/filled.p"
python3 bench/prefix.py

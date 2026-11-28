#!/usr/bin/env bash
set -euo pipefail
image=${1:?Supply a built bot image}
volume=$(docker volume create)
trap 'docker volume rm "$volume" >/dev/null' EXIT
run=(docker run --rm -i -v "$volume:/data" "$image" python -)
code=$("${run[@]}" <<'PY'
from santa.store import Store
s = Store('/data/santa.sqlite3')
code = s.create(1, 'Persistence', name='А')
s.join(code, 2, 'Б')
s.start(code, 1)
s.choose(code, 1, s.cards(code, 1)[0])
print(code)
PY
)
"${run[@]}" "$code" <<'PY'
import sys
from santa.store import Store
s = Store('/data/santa.sqlite3')
code = sys.argv[1]
assert s.room(code, 1).recipient == 'Б'
assert s.choose(code, 2, s.cards(code, 2)[0]) == 'А'
assert s.room(code, 1).status == 'done'
PY

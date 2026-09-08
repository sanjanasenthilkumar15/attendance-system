#!/usr/bin/env bash
# One-command local startup (macOS / Linux)
#   ./run.sh            demo data + API + frontend
#   ./run.sh --live     live FIRMS pull instead of demo
#   ./run.sh --no-seed  skip ingestion (use existing DB)
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd)"
mode="--demo"; seed=1
for a in "$@"; do
  [ "$a" = "--live" ] && mode=""
  [ "$a" = "--no-seed" ] && seed=0
done

echo "== backend deps =="
cd "$root/backend"
[ -d venv ] || python3 -m venv venv
./venv/bin/pip install -q -r requirements.txt

if [ "$seed" = 1 ]; then
  echo "== ingesting (${mode:-LIVE}) =="
  ./venv/bin/python -m pipeline.run $mode
fi

echo "== API on :8000 =="
(./venv/bin/uvicorn main:app --host 0.0.0.0 --port 8000 &)

echo "== frontend on :5173 =="
cd "$root/frontend"
[ -d node_modules ] || npm install
(npm run dev &)

sleep 3
echo
echo "API  -> http://localhost:8000/docs"
echo "App  -> http://localhost:5173"

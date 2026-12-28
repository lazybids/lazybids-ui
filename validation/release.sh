#!/usr/bin/env bash
# Run from either checkout. Only the optional evidence directory survives.
set -euo pipefail
ui=$(cd "$(dirname "$0")/.." && pwd)
checks=$ui/validation
react=$ui/../lazybids-react
work=$(mktemp -d)
cleanup() {
    if [[ -n ${frontend:-} ]]; then kill "$frontend" 2>/dev/null || true; fi
    if [[ -n ${backend:-} ]]; then kill "$backend" 2>/dev/null || true; fi
    rm -rf -- "$work"
}
trap cleanup EXIT
unset PYTHONOPTIMIZE REACT_URL
export PYTHONDONTWRITEBYTECODE=1
export LAZYBIDS_DATABASE_URL="sqlite:///$work/catalogue.sqlite" LAZYBIDS_DATA_PATH="$work/managed"
origin=http://127.0.0.1:8094
cd "$ui"
node assets.mjs
cd "$work"
uv venv --python 3.12 env
uv pip install --python env/bin/python -r "$checks/requirements.txt"
env/bin/python -m playwright install chromium --only-shell
while read -r url file; do
    curl -fsSL --retry 2 --max-time 180 "$url" -o "${file:-${url##*/}}"
done < "$checks/sources.txt"
sha256sum -c "$checks/SHA256SUMS"
env/bin/python "$checks/setup_study.py"
"$ui/.venv/bin/python" -m uvicorn lazybids_ui.main:app --app-dir "$ui" --host 127.0.0.1 --port 8094 --no-access-log &
backend=$!
curl -fsS --retry 12 --retry-connrefused --retry-delay 1 "$origin/" -o /dev/null
kill -0 "$backend"
curl -fsS -o /dev/null -d name=Reference --data-urlencode "folder=$work/reference" "$origin/html/datasets/create"
if [[ ${HTMX_ONLY:-0} != 1 ]]; then
    cd "$react"
    npm run build
    LAZYBIDS_API_ORIGIN=$origin node node_modules/vite/bin/vite.js preview --port 5175 --strictPort &
    frontend=$!
    export REACT_URL=http://127.0.0.1:5175
    cd "$work"
fi
env/bin/python "$checks/references.py"
if [[ -n ${frontend:-} ]]; then kill -0 "$frontend"; fi
env/bin/python "$checks/browser.py"
env/bin/python "$checks/pixels.py"
if [[ -n ${EVIDENCE_DIR:-} ]]; then
    mkdir "$EVIDENCE_DIR"
    cp results/* "$EVIDENCE_DIR/"
fi
echo "Viewer reference checks passed"

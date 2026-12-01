#!/usr/bin/env sh
# Retail-Mesh quickstart: set up and start the full demonstration.
#   1. Python virtual environment with pinned requirements      (.venv/)
#   2. Reviewed relational database, 574 records                (data/preprocessed/retail_mesh.db)
#   3. Knowledge graph: SHACL validation + reproducible demo    (data/knowledge_graph/)
#   4. Knowledge-graph explorer + SPARQL endpoint on :8001, web portal on :8000
# Options: --port N  --kg-port N  --semantic-only  --rebuild-kg  --no-serve  --help
set -eu
cd "$(dirname "$0")"
PORT=8000; KG_PORT=8001; SEMANTIC_ONLY=0; REBUILD_KG=0; SERVE=1
while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT="$2"; shift 2 ;;
    --kg-port) KG_PORT="$2"; shift 2 ;;
    --semantic-only) SEMANTIC_ONLY=1; shift ;;
    --rebuild-kg) REBUILD_KG=1; shift ;;
    --no-serve) SERVE=0; shift ;;
    -h|--help) sed -n '2,7p' "$0"; exit 0 ;;
    *) echo "Unknown option: $1 (see --help)"; exit 2 ;;
  esac
done
step() { printf '\n==> %s\n' "$*"; }

step "1/4 Python environment"
if [ -z "${VIRTUAL_ENV:-}" ]; then
  [ -d .venv ] || python3 -m venv .venv
  . .venv/bin/activate
fi
python -m pip install --quiet --disable-pip-version-check -r requirements.txt
python --version

DB=data/preprocessed/retail_mesh.db
if [ "$SEMANTIC_ONLY" = 0 ]; then
  step "2/4 Relational database (reviewed dataset)"
  if [ ! -f "$DB" ]; then
    python src/main.py --init-only
  elif python scripts/check_database.py "$DB"; then
    echo "Using existing reviewed database $DB"
  else
    echo "WARNING: $DB is an old fixture database, not the reviewed 574-record dataset."
    echo "         Move it aside to rebuild:  mv $DB $DB.old && ./quickstart.sh"
  fi
else
  step "2/4 Relational database skipped (--semantic-only)"
fi

step "3/4 Knowledge graph (ontology + RDF data + OWL RL reasoning + SHACL)"
if [ "$REBUILD_KG" = 1 ] || [ ! -f data/knowledge_graph/retail-mesh-kg.ttl ]; then
  python src/semantic_main.py build
else
  python src/semantic_main.py validate
fi
python src/semantic_main.py demo
python src/semantic_main.py demo --check

[ "$SERVE" = 1 ] || exit 0
step "4/4 Starting servers (Ctrl+C stops both)"
if [ "$SEMANTIC_ONLY" = 1 ]; then
  exec python src/semantic_main.py serve --port "$KG_PORT"
fi
python src/semantic_main.py serve --port "$KG_PORT" &
KG_PID=$!
trap 'kill "$KG_PID" 2>/dev/null || true' EXIT INT TERM
python src/main.py --port "$PORT"

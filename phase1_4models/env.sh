set -eu
umask 077
export ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PATH="$ROOT/.venv/bin:$ROOT/.tools:$PATH" PYTHONPATH="$ROOT/atlas/adapters:$ROOT" PYTHONDONTWRITEBYTECODE=1 LITELLM_LOCAL_MODEL_COST_MAP=True
export IC_ATLAS_ROOT="$ROOT/atlas"
cd "$ROOT"

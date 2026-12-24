#!/usr/bin/env bash
# Start one Server/container instance. API, Worker and Beat share the same
# environment manifest; the Worker retains its normal concurrency.
set -euo pipefail

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
backend_root=$(cd "$script_dir/../.." && pwd)
cd "$backend_root"
python_bin=${PYTHON:-python}
api_port=${API_PORT:-8000}

if [[ -z "${TASK_FILE_ROOT:-}" ]]; then
    echo "TASK_FILE_ROOT is required for a container instance" >&2
    exit 2
fi
mkdir -p "$TASK_FILE_ROOT/logs" "$TASK_FILE_ROOT/celery"
export WRITING_EXPORT_DIR="${WRITING_EXPORT_DIR:-$TASK_FILE_ROOT/exports}"
export CELERY_TASK_ALWAYS_EAGER=FALSE

"$python_bin" -m app.infrastructure.database.migrate init
fingerprint=$("$python_bin" -m app.infrastructure.tasks.namespace --field fingerprint)
export TASK_NAMESPACE_FINGERPRINT="$fingerprint"
queue=$("$python_bin" -m app.infrastructure.tasks.namespace --field queue)
worker_node=$("$python_bin" -m app.infrastructure.tasks.namespace --field worker-node)
beat_file=$("$python_bin" -m app.infrastructure.tasks.namespace --field beat-file)

api_pid=""
worker_pid=""
beat_pid=""
cleanup() {
    for pid in "$beat_pid" "$worker_pid" "$api_pid"; do
        if [[ -n "$pid" ]]; then
            kill -TERM "$pid" 2>/dev/null || true
        fi
    done
    for pid in "$beat_pid" "$worker_pid" "$api_pid"; do
        if [[ -n "$pid" ]]; then
            wait "$pid" 2>/dev/null || true
        fi
    done
}
trap cleanup SIGTERM SIGINT EXIT

echo "Starting API profile=server fingerprint=$fingerprint"
"$python_bin" -m uvicorn app.app:app --host 0.0.0.0 --port "$api_port" --log-level info \
    >"$TASK_FILE_ROOT/logs/api.log" 2>&1 &
api_pid=$!

worker_extra=()
if [[ -n "${TASK_WORKER_CONCURRENCY:-}" ]]; then
    worker_extra+=(--concurrency "$TASK_WORKER_CONCURRENCY")
fi
echo "Starting Worker node=$worker_node queue=$queue fingerprint=$fingerprint"
"$python_bin" -m celery -A app.celery_app worker --loglevel=INFO \
    --queues "$queue" --hostname "$worker_node" \
    --without-gossip --without-mingle --without-heartbeat \
    "${worker_extra[@]}" >"$TASK_FILE_ROOT/logs/worker.log" 2>&1 &
worker_pid=$!

echo "Starting Beat schedule=$beat_file fingerprint=$fingerprint"
"$python_bin" -m celery -A app.celery_app beat --loglevel=INFO \
    --schedule "$beat_file" >"$TASK_FILE_ROOT/logs/beat.log" 2>&1 &
beat_pid=$!

printf '{"profile":"server","api_pid":%s,"worker_pid":%s,"beat_pid":%s,"queue":"%s","worker_node":"%s","fingerprint":"%s"}\n' \
    "$api_pid" "$worker_pid" "$beat_pid" "$queue" "$worker_node" "$fingerprint" \
    >"$TASK_FILE_ROOT/logs/launcher-state.json"

set +e
wait -n
status=$?
set -e
exit "$status"

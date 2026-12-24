#!/bin/bash
set -euo pipefail

# The shared container launcher runs `migrate init` synchronously before any
# main.py/Uvicorn, Worker or Beat process starts; no fixed sleeps are used.
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
exec bash "$script_dir/../m4/start-container.sh"

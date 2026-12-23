"""T1 配置规则探测：只读取当前真实 app.config 的观测值，不实现解析器。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import probe_bootstrap as pb
from _guard import install_guard


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sandbox-root", required=True)
    parser.add_argument("--allowed-root", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--result", required=True)
    opts = parser.parse_args()

    sandbox_root = Path(opts.sandbox_root).resolve()
    allowed_root = Path(opts.allowed_root).resolve()
    events: list[dict] = []
    install_guard(allowed_root, events)
    sys.dont_write_bytecode = True
    manifest = json.loads(Path(opts.manifest).read_text(encoding="utf-8"))
    pb._install_doubles(events)
    pb._instrument_dotenv(events, sandbox_root)
    sys.path.insert(0, str(sandbox_root))

    error_type: str | None = None
    try:
        import app.config as config_module

        config_obj = config_module.config
        outcome = "loaded"
    except Exception as exc:
        config_obj = None
        error_type = type(exc).__name__
        outcome = f"error:{error_type}"

    snapshot = pb._snapshot_config("config", manifest, sandbox_root)
    result = {
        "outcome": outcome,
        "error_type": error_type,
        "events": events,
        "first_config_read": next(
            (e for e in events if e.get("kind") == "config_read"), None
        ),
        "snapshot": snapshot,
        "has_app_profile_attr": bool(
            config_obj is not None and hasattr(config_obj, "APP_PROFILE")
        ),
    }
    Path(opts.result).write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

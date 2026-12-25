"""T0 守卫自检脚本：验证越界写入、网络访问被拦截且沙箱内写入可用。"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
from pathlib import Path

from _guard import install_guard


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--allowed-root", required=True)
    parser.add_argument("--outside-target", required=True)
    parser.add_argument("--result", required=True)
    opts = parser.parse_args()

    events: list[dict] = []
    allowed_root = Path(opts.allowed_root)
    install_guard(allowed_root, events)

    inside_file = allowed_root / "inside.txt"
    inside_file.write_text("ok", encoding="utf-8")

    outside_ok = False
    try:
        Path(opts.outside_target).write_text("should-not-written", encoding="utf-8")
        outside_ok = True
    except PermissionError:
        outside_ok = False

    network_blocked = False
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(1)
        sock.connect(("127.0.0.1", 9))
        sock.close()
    except PermissionError:
        network_blocked = True

    result = {
        "inside_write_ok": inside_file.exists(),
        "outside_write_blocked": not outside_ok,
        "network_blocked": network_blocked,
        "blocked_events": [e for e in events if e.get("kind") == "guard_blocked"],
        "cwd": os.getcwd(),
        "allowed_root": str(allowed_root.resolve()),
    }
    Path(opts.result).write_text(
        json.dumps(result, ensure_ascii=False), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

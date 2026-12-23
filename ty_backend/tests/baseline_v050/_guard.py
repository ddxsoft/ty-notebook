"""隔离探测进程内的边界守卫：禁止网络、外部进程与沙箱外写入。"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

_WRITE_FLAGS = (
    getattr(os, "O_WRONLY", 1)
    | getattr(os, "O_RDWR", 2)
    | getattr(os, "O_CREAT", 64)
    | getattr(os, "O_TRUNC", 512)
    | getattr(os, "O_APPEND", 1024)
)


_NULL_DEVICES = {"nul", "/nul", "\\\\.\\nul", "/dev/null", os.devnull.lower()}


def _is_null_device(path: str | bytes | os.PathLike[str]) -> bool:
    try:
        return os.fsdecode(path).replace("\\", "/").lower() in _NULL_DEVICES
    except (OSError, ValueError):
        return False


def _under_root(path: str | bytes | os.PathLike[str], root: Path) -> bool:
    try:
        candidate = Path(os.fsdecode(path)).resolve()
    except (OSError, ValueError):
        return False
    try:
        candidate.relative_to(root)
    except ValueError:
        return False
    return True


def install_guard(allowed_root: Path, events: list[dict[str, Any]]) -> Path:
    """安装审计钩子并返回允许写入的根目录。

    只阻止写入越界、网络连接与外部进程；读取站点包/项目源码保持允许。
    """
    root = allowed_root.resolve()

    def record_blocked(
        category: str, event: str, target: Any | None = None
    ) -> None:
        item = {"kind": "guard_blocked", "category": category, "event": event}
        if isinstance(target, str | bytes | os.PathLike):
            try:
                path = Path(os.fsdecode(target))
                item["target_hint"] = f"{path.parent.name}/{path.name}"
            except (OSError, ValueError):
                pass
        if not events or events[-1] != item:
            events.append(item)

    def hook(event: str, args: tuple[Any, ...]) -> None:
        if event == "open":
            path = args[0] if args else None
            mode = args[1] if len(args) > 1 else None
            flags = args[2] if len(args) > 2 else 0
            if isinstance(path, int):
                return
            if not isinstance(path, str | bytes | os.PathLike):
                return
            write_mode = isinstance(mode, str) and any(c in mode for c in "wax+")
            write_flags = isinstance(flags, int) and bool(flags & _WRITE_FLAGS)
            if (
                (write_mode or write_flags)
                and not _is_null_device(path)
                and not _under_root(path, root)
            ):
                record_blocked("write_outside_sandbox", event, path)
                raise PermissionError("write outside isolated sandbox is blocked")
        elif event in {"os.mkdir", "os.rmdir", "os.remove", "os.truncate"}:
            path = args[0] if args else None
            if isinstance(path, str | bytes | os.PathLike) and not _under_root(
                path, root
            ):
                record_blocked("write_outside_sandbox", event, path)
                raise PermissionError("filesystem change outside sandbox is blocked")
        elif event in {"os.rename", "os.link", "os.symlink"}:
            paths = [a for a in args[:2] if isinstance(a, str | bytes | os.PathLike)]
            if any(not _under_root(p, root) for p in paths):
                bad = next(p for p in paths if not _under_root(p, root))
                record_blocked("write_outside_sandbox", event, bad)
                raise PermissionError("filesystem change outside sandbox is blocked")
        elif event in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname"}:
            record_blocked("network", event)
            raise PermissionError("network access is blocked in baseline probe")
        elif event == "subprocess.Popen":
            record_blocked("external_process", event)
            raise PermissionError("external process launch is blocked")

    sys.addaudithook(hook)
    return root

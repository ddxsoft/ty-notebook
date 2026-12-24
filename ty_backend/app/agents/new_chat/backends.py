"""Backend routing and storage isolation for Taiyi DeepAgent M4 features."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

from deepagents.backends import (
    CompositeBackend,
    FilesystemBackend,
    StateBackend,
    StoreBackend,
)
from deepagents.backends.protocol import (
    PERMISSION_DENIED,
    BackendProtocol,
    DeleteResult,
    EditResult,
    FileDownloadResponse,
    FileUploadResponse,
    GlobResult,
    GrepResult,
    LsResult,
    ReadResult,
    WriteResult,
)
from deepagents.middleware import FilesystemPermission
from langgraph.store.base import BaseStore

SKILLS_DIR = Path(__file__).resolve().parent / "skills"
SKILLS_MOUNT_PREFIX = "/skills/"
MEMORIES_MOUNT_PREFIX = "/memories/"

_UNSAFE_NAMESPACE_CHARS = re.compile(r"[^A-Za-z0-9\-_.@+:~]")


def _safe_namespace_component(value: Any, field_name: str) -> str:
    text = str(value).strip()
    if not text:
        raise ValueError(f"TaiyiContext.{field_name} is required for memory isolation")
    if (
        text != str(value)
        or text in {".", ".."}
        or _UNSAFE_NAMESPACE_CHARS.search(text)
    ):
        raise ValueError(f"Invalid {field_name}")
    return text


def taiyi_memory_namespace(runtime: Any) -> tuple[str, ...]:
    """Return a strict per-(search space, user) namespace for persistent memories."""
    context = getattr(runtime, "context", None)
    if context is None:
        raise ValueError("TaiyiContext is required to access long-term memories")
    search_space_id = getattr(context, "search_space_id", None)
    user_id = getattr(context, "user_id", None)
    if search_space_id is None or user_id is None:
        raise ValueError("TaiyiContext.search_space_id and user_id are required")

    return (
        "spaces",
        _safe_namespace_component(search_space_id, "search_space_id"),
        "users",
        _safe_namespace_component(user_id, "user_id"),
        "memories",
    )


class ReadOnlySkillsBackend(BackendProtocol):
    """Expose bundled skills through virtual paths while denying every mutation."""

    __slots__ = ("_inner",)

    def __init__(self, skills_dir: str | Path) -> None:
        self._inner = FilesystemBackend(root_dir=skills_dir, virtual_mode=True)

    def ls(self, path: str) -> LsResult:
        try:
            return self._inner.ls(path)
        except (OSError, ValueError) as exc:
            return LsResult(error=str(exc))

    async def als(self, path: str) -> LsResult:
        return await asyncio.to_thread(self.ls, path)

    def read(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        try:
            return self._inner.read(file_path, offset=offset, limit=limit)
        except (OSError, ValueError) as exc:
            return ReadResult(error=str(exc))

    async def aread(
        self, file_path: str, offset: int = 0, limit: int = 2000
    ) -> ReadResult:
        return await asyncio.to_thread(self.read, file_path, offset, limit)

    def grep(
        self,
        pattern: str,
        path: str | None = None,
        glob: str | None = None,
        *,
        max_count: int | None = None,
        context_lines: int = 0,
        ignore_case: bool = False,
    ) -> GrepResult:
        try:
            return self._inner.grep(
                pattern,
                path=path,
                glob=glob,
                max_count=max_count,
                context_lines=context_lines,
                ignore_case=ignore_case,
            )
        except (OSError, ValueError) as exc:
            return GrepResult(error=str(exc))

    async def agrep(
        self,
        pattern: str,
        path: str | None = None,
        glob: str | None = None,
        *,
        max_count: int | None = None,
        context_lines: int = 0,
        ignore_case: bool = False,
    ) -> GrepResult:
        return await asyncio.to_thread(
            self.grep,
            pattern,
            path,
            glob,
            max_count=max_count,
            context_lines=context_lines,
            ignore_case=ignore_case,
        )

    def glob(self, pattern: str, path: str | None = None) -> GlobResult:
        try:
            return self._inner.glob(pattern, path=path)
        except (OSError, ValueError) as exc:
            return GlobResult(error=str(exc))

    async def aglob(self, pattern: str, path: str | None = None) -> GlobResult:
        return await asyncio.to_thread(self.glob, pattern, path)

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        return self._inner.download_files(paths)

    async def adownload_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        return await asyncio.to_thread(self.download_files, paths)

    def write(self, file_path: str, content: str) -> WriteResult:
        return WriteResult(error=PERMISSION_DENIED)

    async def awrite(self, file_path: str, content: str) -> WriteResult:
        return self.write(file_path, content)

    def edit(
        self,
        file_path: str,
        old_string: str,
        new_string: str,
        replace_all: bool = False,
    ) -> EditResult:
        return EditResult(error=PERMISSION_DENIED)

    async def aedit(
        self,
        file_path: str,
        old_string: str,
        new_string: str,
        replace_all: bool = False,
    ) -> EditResult:
        return self.edit(file_path, old_string, new_string, replace_all)

    def delete(self, file_path: str) -> DeleteResult:
        return DeleteResult(error=PERMISSION_DENIED)

    async def adelete(self, file_path: str) -> DeleteResult:
        return self.delete(file_path)

    def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        return [
            FileUploadResponse(path=file_path, error=PERMISSION_DENIED)
            for file_path, _content in files
        ]

    async def aupload_files(
        self, files: list[tuple[str, bytes]]
    ) -> list[FileUploadResponse]:
        return self.upload_files(files)


def _reserved(path: str) -> bool:
    parts = path.replace("\\", "/").split("/")
    return ".." in parts or next((p for p in parts if p not in {"", "."}), "") in {
        "skills",
        "memories",
    }


class ChatStateBackend(StateBackend):
    """Never let an unmounted virtual directory become writable state."""

    def write(self, file_path, content):
        if _reserved(file_path):
            return WriteResult(error=PERMISSION_DENIED)
        return super().write(file_path, content)

    def edit(self, file_path, old_string, new_string, replace_all=False):
        if _reserved(file_path):
            return EditResult(error=PERMISSION_DENIED)
        return super().edit(file_path, old_string, new_string, replace_all)

    def delete(self, file_path):
        if _reserved(file_path):
            return DeleteResult(error=PERMISSION_DENIED)
        return super().delete(file_path)

    def upload_files(self, files):
        if any(_reserved(path) for path, _ in files):
            return [
                FileUploadResponse(path=path, error=PERMISSION_DENIED)
                for path, _ in files
            ]
        return super().upload_files(files)


class ChatCompositeBackend(CompositeBackend):
    def _get_backend_and_key(self, key):
        if ".." in key.replace("\\", "/").split("/"):
            return self.default, key
        return super()._get_backend_and_key(key)


def build_taiyi_backend(
    *,
    include_skills: bool = True,
    include_memories: bool = False,
    store: BaseStore | None = None,
) -> BackendProtocol:
    """Build the virtual backend: ephemeral state plus optional read-only routes."""
    routes: dict[str, BackendProtocol] = {}
    if include_skills:
        routes[SKILLS_MOUNT_PREFIX] = ReadOnlySkillsBackend(SKILLS_DIR)
    if include_memories:
        routes[MEMORIES_MOUNT_PREFIX] = StoreBackend(
            namespace=taiyi_memory_namespace,
            store=store,
        )
    if not routes:
        return ChatStateBackend()
    return ChatCompositeBackend(default=ChatStateBackend(), routes=routes)


def build_taiyi_permissions() -> list[FilesystemPermission]:
    """Deny tool-level writes below /skills/ as defense in depth."""
    return [
        FilesystemPermission(
            operations=["write"],
            paths=["/skills/**"],
            mode="deny",
        )
    ]

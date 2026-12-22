"""Unit tests for read-only skills backend, composite routing, and SKILL.md discovery."""

import pytest
from deepagents.backends import CompositeBackend, StateBackend
from deepagents.middleware.skills import SkillsMiddleware
from langgraph.store.memory import InMemoryStore

from app.agents.new_chat.backends import (
    SKILLS_DIR,
    SKILLS_MOUNT_PREFIX,
    ReadOnlySkillsBackend,
    build_taiyi_backend,
    build_taiyi_permissions,
)


def _read_content(result) -> str:
    assert result.error is None
    assert result.file_data is not None
    return result.file_data["content"]


def test_skills_directory_contains_valid_skill_files():
    assert SKILLS_DIR.is_dir()
    expected_skills = ["zenkb-evidence-research", "podcast-briefing"]
    for name in expected_skills:
        skill_md = SKILLS_DIR / name / "SKILL.md"
        assert skill_md.is_file()
        content = skill_md.read_text(encoding="utf-8")
        assert f"name: {name}" in content
        assert "description:" in content


def test_read_only_skills_backend_allows_read_and_blocks_all_mutations():
    backend = ReadOnlySkillsBackend(SKILLS_DIR)

    # Reading an existing skill works
    res = backend.read("/zenkb-evidence-research/SKILL.md")
    assert "zenkb-evidence-research" in _read_content(res)

    # Path traversal rejected with a structured backend error
    traversal = backend.read("/../../pyproject.toml")
    assert traversal.error is not None

    # Write / edit / delete strictly denied
    w = backend.write("/zenkb-evidence-research/evil.md", "hacked")
    assert w.error is not None
    assert not (SKILLS_DIR / "zenkb-evidence-research" / "evil.md").exists()

    e = backend.edit("/zenkb-evidence-research/SKILL.md", "name:", "hacked:")
    assert e.error is not None
    assert "name: zenkb-evidence-research" in (
        SKILLS_DIR / "zenkb-evidence-research" / "SKILL.md"
    ).read_text(encoding="utf-8")

    d = backend.delete("/zenkb-evidence-research/SKILL.md")
    assert d.error is not None
    assert (SKILLS_DIR / "zenkb-evidence-research" / "SKILL.md").is_file()

    uploads = backend.upload_files([("/zenkb-evidence-research/evil.md", b"hacked")])
    assert len(uploads) == 1
    assert uploads[0].error is not None
    assert not (SKILLS_DIR / "zenkb-evidence-research" / "evil.md").exists()


@pytest.mark.asyncio
async def test_read_only_skills_backend_blocks_async_mutations():
    backend = ReadOnlySkillsBackend(SKILLS_DIR)

    assert (await backend.awrite("/podcast-briefing/evil.md", "x")).error is not None
    assert (
        await backend.aedit("/podcast-briefing/SKILL.md", "name:", "hacked:")
    ).error is not None
    assert (await backend.adelete("/podcast-briefing/SKILL.md")).error is not None
    uploads = await backend.aupload_files([("/podcast-briefing/evil.md", b"x")])
    assert uploads[0].error is not None
    assert not (SKILLS_DIR / "podcast-briefing" / "evil.md").exists()


@pytest.mark.asyncio
async def test_composite_backend_exposes_skills_and_permissions():
    assert isinstance(
        build_taiyi_backend(include_skills=False, include_memories=False),
        StateBackend,
    )

    backend = build_taiyi_backend(include_skills=True, include_memories=False)
    assert isinstance(backend, CompositeBackend)
    assert "/skills/" in backend.routes
    assert isinstance(backend.routes["/skills/"], ReadOnlySkillsBackend)

    perms = build_taiyi_permissions()
    assert len(perms) >= 1
    assert perms[0].mode == "deny"
    assert "write" in perms[0].operations
    assert "/skills/**" in perms[0].paths

    # Verify SkillsMiddleware loads both SKILL.md metadata entries via /skills/.
    mw = SkillsMiddleware(backend=backend, sources=[SKILLS_MOUNT_PREFIX])
    loaded = await mw.abefore_agent({}, None, {})
    assert loaded is not None
    assert loaded["skills_load_errors"] == []
    names = {skill["name"] for skill in loaded["skills_metadata"]}
    assert {"zenkb-evidence-research", "podcast-briefing"}.issubset(names)
    for skill in loaded["skills_metadata"]:
        assert skill["path"].startswith("/skills/")

    # Verify InMemoryStore can be mounted on /memories/ when enabled
    mem_backend = build_taiyi_backend(
        include_skills=True,
        include_memories=True,
        store=InMemoryStore(),
    )
    assert isinstance(mem_backend, CompositeBackend)
    assert "/memories/" in mem_backend.routes
    assert "/skills/" in mem_backend.routes

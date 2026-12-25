import pytest

from app.infrastructure import local_settings as s
from app.infrastructure.local_launcher import _is_clean_for_init


def test_store(tmp_path):
    path = tmp_path / "local-settings.json"
    (tmp_path / "local-secret.key").touch()
    base = {"LLM_MODEL": "old", "LLM_API_KEY": "env"}
    doc = s.write_local_settings_patch(
        path,
        "key",
        values={"LLM_MODEL": "new"},
        secrets={"LLM_API_KEY": "sk-private1234"},
    )
    assert doc.revision == 1 and "sk-private1234" not in path.read_text()
    assert _is_clean_for_init(tmp_path)
    assert (
        s.read_local_settings_file(path, "key").secrets["LLM_API_KEY"]
        == "sk-private1234"
    )
    bad = s.read_local_settings_file(path, "wrong")
    assert bad.warnings and bad.values["LLM_MODEL"] == "new" and not bad.secrets
    doc = s.write_local_settings_patch(
        path,
        "key",
        values={"LLM_MODEL": None},
        secrets={"LLM_API_KEY": {"action": "unset"}},
    )
    r = s.resolve_effective_settings(base, doc)
    assert (
        doc.revision == 2
        and r["LLM_MODEL"].value == "old"
        and not r["LLM_API_KEY"].value
    )
    doc = s.write_local_settings_patch(
        path, "key", secrets={"LLM_API_KEY": {"action": "clear"}}, unset=["LLM_MODEL"]
    )
    assert s.resolve_effective_settings(base, doc)["LLM_API_KEY"].value == "env"
    assert doc.unset == ["LLM_MODEL"]
    path.write_text("{")
    assert s.read_local_settings_file(path, "key").warnings


@pytest.mark.parametrize(
    "patch",
    [{"values": {k: "x"}} for k in ("DATABASE_URL", "SECRET_KEY", "APP_PROFILE")]
    + [{"secrets": {"LLM_API_KEY": "key"}}],
)
def test_invalid(tmp_path, patch):
    with pytest.raises(ValueError):
        s.write_local_settings_patch(tmp_path / "file", None, **patch)

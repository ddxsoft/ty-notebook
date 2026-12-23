"""T2 真实 SQLite 文件基线：编译审计、替身建库、约束与身份复用。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from tests.baseline_v050._isolation import (
    BASE_DIR,
    build_isolated_env,
    run_script,
)


def _run_probe(tmp_path: Path) -> tuple[dict, Path]:
    allowed_root = tmp_path
    db_path = tmp_path / "sqlite_probe.db"
    result_path = tmp_path / "sqlite_probe_result.json"
    env = build_isolated_env(tmp_path / "envroot")
    result = run_script(
        sys.executable,
        BASE_DIR / "probe_sqlite.py",
        args=[
            "--backend-root",
            str(BASE_DIR.parent.parent),
            "--allowed-root",
            str(allowed_root),
            "--db-path",
            str(db_path),
            "--result",
            str(result_path),
        ],
        env=env,
        cwd=tmp_path,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result_path.read_text(encoding="utf-8")), db_path


def test_sqlite_compile_audit_and_adapted_file_database(tmp_path: Path) -> None:
    data, db_path = _run_probe(tmp_path)

    assert db_path.exists()
    assert db_path.resolve().is_relative_to(tmp_path.resolve())

    audit = data["compile_audit"]
    assert audit["table_count"] == 26
    assert audit["failing_table_count"] == 16
    failures = {item["table"]: item for item in audit["failures"]}
    assert failures["new_chat_messages"]["first_failing_column"] == "content"
    assert failures["documents"]["first_failing_column"] == "blocknote_document"
    assert failures["searchspaces"]["first_failing_column"] == "zenkb_collection_ids"
    assert failures["search_space_roles"]["first_failing_column"] == "permissions"
    assert failures["reader_items"]["first_failing_column"] == "item_metadata"
    assert failures["books"]["first_failing_column"] == "style_guide"
    assert audit["type_counts"]["jsonb"] >= 1
    assert audit["type_counts"]["array"] >= 1
    assert audit["type_counts"]["vector"] == 2
    assert audit["type_counts"]["pg_uuid"] >= 1

    adapted = data["adapted"]
    assert adapted["create_all_succeeded"] is True
    assert adapted["table_count_created"] == 26
    assert adapted["replacement_count"] > 0
    assert any("JSONB->JSON" in item for item in adapted["replaced_samples"])
    assert any("UUID->GUID" in item for item in adapted["replaced_samples"])

    pragmas = data["pragmas"]
    for label in ("conn1", "conn2", "reopened_after_dispose"):
        snap = pragmas[label]
        assert snap["foreign_keys"] == 1, (label, snap)
        assert snap["busy_timeout"] == 5000, (label, snap)
        assert snap["journal_mode"].lower() == "wal", (label, snap)
        assert snap["synchronous"] == 1, (label, snap)

    schema = data["schema"]
    assert schema["collection_readback"] == {
        "A": None,
        "B": [],
        "C": ["collection-synthetic"],
    }
    assert schema["permissions_readback"] == ["*", "documents:read"]
    assert schema["uuid_join"]["user_id_is_uuid"] is True
    assert schema["uuid_join"]["user_id_matches"] is True
    assert schema["uuid_join"]["space_name"] == "space-A"
    assert schema["uuid_join"]["role_name"] == "Owner"
    assert schema["uuid_join"]["is_owner"] is True
    assert schema["raw_uuid_storage"]["user_id_length"] == 36
    assert schema["raw_uuid_storage"]["user_id_has_hyphen"] is True
    assert schema["raw_uuid_storage"]["space_user_id_length"] == 36
    assert schema["raw_uuid_storage"]["space_user_id_equals_user_id"] is True
    assert schema["foreign_key_check_rows"] == 0
    assert schema["integrity_check"] == "ok"
    assert schema["illegal_foreign_key_rejected"] is True

    fts = data["fts"]
    assert fts["fts5_compiled"] is True
    assert fts["queries"]["琴"] == {
        "match_count": 0,
        "match_bm25": [],
        "literal_count": 1,
    }
    assert fts["queries"]["古琴"] == {
        "match_count": 0,
        "match_bm25": [],
        "literal_count": 1,
    }
    assert fts["queries"]["古琴谱"]["match_count"] == 1
    assert fts["queries"]["古琴谱"]["literal_count"] == 1

    sample = schema["identity_reuse_sample"]
    assert sample["deleted_thread"]["space"] == "A"
    assert sample["new_thread"]["space"] == "B"
    assert sample["max_thread_id_reused"] is True
    assert sample["messages_of_deleted_thread_after_cascade"] == 0
    assert sample["saver_key"] == str(sample["new_thread"]["id"])
    assert sample["old_checkpoint_boundary"] == "space-A"
    assert sample["old_checkpoint_readable_by_new_thread"] is True
    assert sample["late_task_lookup_thread_space"] == "B"
    assert sample["late_message_landed_in_space"] == "B"
    assert sample["space_b_message_count_after_late_write"] >= 1
    assert sample["space_a_message_count_after_delete"] == 0
    assert sample["late_writeback_checkpoint_boundary"] == "space-A"
    assert data["guard_events"] == []

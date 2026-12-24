"""T8 Local: exercise the shared business scenario on the real SQLite file DB."""

from __future__ import annotations

import json
from pathlib import Path

from tests.m4 import business_flow


def test_local_business_flow(probe, tmp_path):
    source = Path(business_flow.__file__).read_text(encoding="utf-8")
    sample = tmp_path / "shared-sample.md"
    export_dir = tmp_path / "exports"
    code = (
        "import json\n"
        f"exec(compile({source!r}, 'business_flow.py', 'exec'), globals())\n"
        f"result = asyncio.run(exercise_business_flow({{'sample_path': {str(sample)!r}, 'export_dir': {str(export_dir)!r}}}))\n"
        "print('FLOW_RESULT=' + json.dumps(result, ensure_ascii=False))\n"
    )
    output = probe(code)
    line = next(
        row for row in reversed(output.splitlines()) if row.startswith("FLOW_RESULT=")
    )
    result = json.loads(line.removeprefix("FLOW_RESULT="))
    assert result["bookmark_after"] == result["bookmark_before"]
    assert result["published_bookmark_after"] == result["published_bookmark_before"]
    assert result["source_locator"] == result["excerpt_locator"]
    assert result["approved_version"] == result["old_version"] + 1
    assert result["published_count"] == 1
    assert result["provider_calls"] == 1
    assert result["export_files"] == 1
    assert result["saved_translation"] == "人工改写译文"
    assert result["unauthorized_status"] == 403
    assert result["cross_read_status"] == 403

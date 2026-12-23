"""生成 Local SQLite 冻结基线（开发期一次性工具）。

在 Local 配置下导入 ORM 元数据，逐表编译 SQLite DDL，写入
``alembic_sqlite/versions/0001_local.py``。迁移脚本只包含静态语句，
运行时不导入 ORM。

用法（ty_backend 根目录）：
    APP_PROFILE=local DATABASE_URL=sqlite+aiosqlite:///./data/ty-notebook.db \
        python scripts/dev/freeze_local_schema.py
"""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND_ROOT))

OUTPUT = BACKEND_ROOT / "alembic_sqlite" / "versions" / "0001_local.py"

LOCAL_INSTANCE_DDL = """
CREATE TABLE local_instance (
    id INTEGER NOT NULL,
    instance_id VARCHAR(36) NOT NULL,
    profile VARCHAR(16) NOT NULL,
    business_file VARCHAR(255) NOT NULL,
    checkpoint_file VARCHAR(255) NOT NULL,
    schema_version VARCHAR(64) NOT NULL,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (instance_id)
)
""".strip()


def render() -> str:
    from sqlalchemy.dialects import sqlite
    from sqlalchemy.schema import CreateIndex, CreateTable

    import app.db as db

    dialect = sqlite.dialect()
    statements: list[str] = []
    for table in db.Base.metadata.sorted_tables:
        statements.append(str(CreateTable(table).compile(dialect=dialect)).strip())
        for index in sorted(table.indexes, key=lambda item: item.name or ""):
            statements.append(str(CreateIndex(index).compile(dialect=dialect)).strip())
    statements.append(LOCAL_INSTANCE_DDL)

    body = ",\n".join(f"    {statement!r}" for statement in statements)
    return (
        '"""Local SQLite 冻结基线（由 scripts/dev/freeze_local_schema.py 生成）。\n\n'
        "本文件只包含静态 DDL，不导入 app 或 ORM；后续结构变更请新增 revision。\n"
        '"""\n\n'
        "from __future__ import annotations\n\n"
        "from alembic import op\n\n"
        'revision = "0001_local"\n'
        "down_revision = None\n"
        "branch_labels = None\n"
        "depends_on = None\n\n"
        "STATEMENTS: tuple[str, ...] = (\n"
        f"{body},\n"
        ")\n\n\n"
        "def upgrade() -> None:\n"
        "    bind = op.get_bind()\n"
        "    for statement in STATEMENTS:\n"
        "        bind.exec_driver_sql(statement)\n\n\n"
        "def downgrade() -> None:\n"
        '    raise RuntimeError("Local 基线不支持降级：请从备份恢复业务库与配套文件")\n'
    )


def main() -> int:
    content = render()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(content, encoding="utf-8", newline="\n")
    print(f"wrote {OUTPUT} ({len(content)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

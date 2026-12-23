"""Require the one-shot PostgreSQL job identity before running test DDL or DML."""

import os
import re

from sqlalchemy.engine import make_url


def markers():
    return {
        k: v
        for k, v in os.environ.items()
        if k.startswith("V050_TEST_PG_") and not k.endswith("URL")
    }


def verify_target(url, env):
    import psycopg

    target = make_url(url)
    role = env.get("V050_TEST_PG_EXPECTED_ROLE", "")
    instance = env.get("V050_TEST_PG_INSTANCE_ID", "")
    suffix = role.removeprefix("v050_role_")
    if not (
        re.fullmatch("v050_role_[a-f0-9]{8}", role)
        and re.fullmatch("v050-instance-[a-f0-9]{16}", instance)
        and target.drivername == "postgresql+asyncpg"
        and not target.query
        and target.host == "127.0.0.1"
        and target.port
        and str(target.port) == env.get("V050_TEST_PG_SERVER_VERSION")
        and target.username == role
        and target.password
        and target.database
        in {f"v050_{name}_{suffix}" for name in ("mig", "orm", "start")}
    ):
        raise RuntimeError("unverified PG test target")
    with psycopg.connect(
        url.replace("postgresql+asyncpg://", "postgresql://", 1), connect_timeout=4
    ) as conn:
        row = conn.execute(
            "SELECT current_database(),current_user,current_setting('v050.instance_id',true),current_setting('v050.role_marker',true)"
        ).fetchone()
        if row != (target.database, role, instance, role):
            raise RuntimeError("PG job identity mismatch")

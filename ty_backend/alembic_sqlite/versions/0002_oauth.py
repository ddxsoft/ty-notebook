"""Freeze the optional Google identity table at creation or explicit upgrade."""
from alembic import op

revision = "0002_oauth"
down_revision = "0001_local"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_context().config.attributes.get("google"):
        op.execute("""CREATE TABLE oauth_account (
            id CHAR(36) NOT NULL PRIMARY KEY,
            user_id CHAR(36) NOT NULL,
            oauth_name VARCHAR(100) NOT NULL,
            access_token VARCHAR(1024) NOT NULL,
            expires_at INTEGER,
            refresh_token VARCHAR(1024),
            account_id VARCHAR(320) NOT NULL,
            account_email VARCHAR(320) NOT NULL,
            FOREIGN KEY(user_id) REFERENCES user (id) ON DELETE CASCADE
        )""")
        op.execute("CREATE INDEX ix_oauth_account_oauth_name ON oauth_account (oauth_name)")
        op.execute("CREATE INDEX ix_oauth_account_account_id ON oauth_account (account_id)")


def downgrade():
    raise RuntimeError("Restore the pre-upgrade pair to preserve OAuth records")

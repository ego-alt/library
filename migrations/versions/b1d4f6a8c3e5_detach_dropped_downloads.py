"""detach downloads from book requests that were dropped

A dropped request's downloads kept its id, which SQLite gives to the next
request: that book then had another's downloads.

Revision ID: b1d4f6a8c3e5
Revises: a9c3e5f7b2d4
Create Date: 2026-12-23

"""
from alembic import op

revision = "b1d4f6a8c3e5"
down_revision = "a9c3e5f7b2d4"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        UPDATE downloads SET book_request_id = NULL
        WHERE book_request_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM book_requests
            WHERE book_requests.id = downloads.book_request_id AND book_requests.created_at <= downloads.created_at
        )
    """)


def downgrade():
    pass

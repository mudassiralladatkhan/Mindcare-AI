"""Initial MindCare AI 2.0 schema (22 core relational tables).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-25
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from app.models.entities import Base

revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind, checkfirst=True)

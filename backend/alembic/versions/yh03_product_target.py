"""Yantirka Hydraulics: default jobs-per-hour target on job-work products.

Revision ID: yh03
Revises: yh02
Create Date: 2026-12-21 01:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'yh03'
down_revision: Union[str, None] = 'yh02'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('jw_products', sa.Column('target_jobs_per_hour', sa.Numeric(10, 2), nullable=True))
    op.create_check_constraint(op.f('ck_jw_products_target_positive'), 'jw_products', 'target_jobs_per_hour IS NULL OR target_jobs_per_hour > 0')


def downgrade() -> None:
    op.drop_constraint(op.f('ck_jw_products_target_positive'), 'jw_products', type_='check')
    op.drop_column('jw_products', 'target_jobs_per_hour')

"""Yantirka Hydraulics: daily wage on employees, jobs-per-hour target on DC lines.

Revision ID: yh02
Revises: yh01
Create Date: 2026-12-21 00:10:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'yh02'
down_revision: Union[str, None] = 'yh01'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('employees', sa.Column('daily_wage', sa.Numeric(18, 2), nullable=True))
    op.create_check_constraint(op.f('ck_employees_daily_wage_non_negative'), 'employees', 'daily_wage IS NULL OR daily_wage >= 0')
    op.add_column('jw_inward_dc_lines', sa.Column('target_jobs_per_hour', sa.Numeric(10, 2), nullable=True))
    op.create_check_constraint(op.f('ck_jw_inward_dc_lines_target_positive'), 'jw_inward_dc_lines', 'target_jobs_per_hour IS NULL OR target_jobs_per_hour > 0')


def downgrade() -> None:
    op.drop_constraint(op.f('ck_jw_inward_dc_lines_target_positive'), 'jw_inward_dc_lines', type_='check')
    op.drop_column('jw_inward_dc_lines', 'target_jobs_per_hour')
    op.drop_constraint(op.f('ck_employees_daily_wage_non_negative'), 'employees', type_='check')
    op.drop_column('employees', 'daily_wage')

"""Yantirka Hydraulics: 12-hour shift pay per employee (the daily wage is the 8-hour shift pay).

Revision ID: yh04
Revises: yh03
Create Date: 2026-12-21 10:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'yh04'
down_revision: Union[str, None] = 'yh03'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('employees', sa.Column('shift_pay_12h', sa.Numeric(18, 2), nullable=True))
    op.create_check_constraint(op.f('ck_employees_shift_pay_12h_non_negative'), 'employees', 'shift_pay_12h IS NULL OR shift_pay_12h >= 0')


def downgrade() -> None:
    op.drop_constraint(op.f('ck_employees_shift_pay_12h_non_negative'), 'employees', type_='check')
    op.drop_column('employees', 'shift_pay_12h')

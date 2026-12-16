"""estado de archivos

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa


revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('archivos', schema=None) as batch_op:
        batch_op.add_column(sa.Column('estado', sa.String(length=12), server_default='ACTIVO', nullable=False))
        batch_op.add_column(sa.Column('eliminado_por', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('eliminado_en', sa.DateTime(), nullable=True))
    # SQLite no admite agregar una llave foránea a una tabla existente; en PostgreSQL sí.
    if op.get_bind().dialect.name == "postgresql":
        op.create_foreign_key('fk_archivos_eliminado_por', 'archivos', 'usuarios', ['eliminado_por'], ['id'])


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.drop_constraint('fk_archivos_eliminado_por', 'archivos', type_='foreignkey')
    with op.batch_alter_table('archivos', schema=None) as batch_op:
        batch_op.drop_column('eliminado_en')
        batch_op.drop_column('eliminado_por')
        batch_op.drop_column('estado')

"""Vínculo cidadão–empresa confirmado por admin: marca para desfazer, sem apagar a linha.

A auditoria continua em controle.auditoria. Esta revisão só acrescenta colunas.
Idempotente. Reverter o código não remove o que já foi gravado.

Revision ID: 0057
Revises: 0056
"""
from alembic import op

revision = "0057"
down_revision = "0056"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE silver.cidadao_empresa "
        "ADD COLUMN IF NOT EXISTS ativo boolean NOT NULL DEFAULT true"
    )
    op.execute("ALTER TABLE silver.cidadao_empresa ADD COLUMN IF NOT EXISTS removido_em timestamptz")
    op.execute("ALTER TABLE silver.cidadao_empresa ADD COLUMN IF NOT EXISTS removido_por varchar(200)")
    op.execute("ALTER TABLE silver.cidadao_empresa ADD COLUMN IF NOT EXISTS motivo_remocao text")


def downgrade() -> None:
    # A revisão só acrescenta. A linha do vínculo e a auditoria permanecem.
    pass

"""Índice GIN pg_trgm em gold.cidadao_sistemas.nome para busca ILIKE '%termo%'.

A extensão pg_trgm já existe desde a migração 0002. Esta revisão só acrescenta o índice.
Idempotente. Reverter remove apenas o índice, sem apagar dados.

Revision ID: 0058
Revises: 0057
"""
from alembic import op

revision = "0058"
down_revision = "0057"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Cria extensão se não existir (já deveria estar desde 0002, mas garante)
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    # Índice GIN para busca ILIKE '%termo%' em gold.cidadao_sistemas.nome
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_cidadao_sistemas_nome_gin "
        "ON gold.cidadao_sistemas USING gin (nome gin_trgm_ops)"
    )


def downgrade() -> None:
    # Remove o índice, mantém a extensão e os dados
    op.execute("DROP INDEX IF EXISTS gold.idx_cidadao_sistemas_nome_gin")

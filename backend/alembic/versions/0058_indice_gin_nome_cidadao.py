"""Índice GIN pg_trgm em gold.cidadao_sistemas.nome para busca ILIKE '%termo%'.

A extensão pg_trgm já existe desde a migração 0002. Esta revisão só acrescenta o índice.
Idempotente. Reverter remove apenas o índice, sem apagar dados.

CONCURRENTLY: Não usado. Avaliação da revisão do PR #124:
- CREATE INDEX sem CONCURRENTLY bloqueia escritas na tabela enquanto constrói o índice.
- Índices GIN são mais rápidos de criar que B-tree para trigramas.
- Com centenas de milhares de linhas (~300-500k em produção), a criação leva poucos segundos (<10s).
- A migração roda no boot (`alembic upgrade head` no Dockerfile), antes do uvicorn subir, então não há
  tráfego concorrente e o bloqueio não afeta usuários.
- CONCURRENTLY não pode rodar dentro de transação (Alembic usa transações por padrão), exigiria
  op.execute("COMMIT") antes e configuração especial.
- Conclusão: bloqueio curto no boot é aceitável; manter CREATE INDEX normal (dentro de transação).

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
    # Sem CONCURRENTLY: criação rápida (<10s) no boot, antes do tráfego (ver docstring)
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_cidadao_sistemas_nome_gin "
        "ON gold.cidadao_sistemas USING gin (nome gin_trgm_ops)"
    )


def downgrade() -> None:
    # Remove o índice, mantém a extensão e os dados
    op.execute("DROP INDEX IF EXISTS gold.idx_cidadao_sistemas_nome_gin")

"""Índice GIN pg_trgm em gold.cidadao_sistemas.nome para busca ILIKE '%termo%'.

A extensão pg_trgm já existe desde a migração 0052 (genealogia). Esta revisão só acrescenta o índice.
Idempotente. Reverter remove apenas o índice, sem apagar dados.

Proteção: Usa SAVEPOINT (igual à 0052) para tolerar ambientes sem pg_trgm disponível ou sem permissão
para criar a extensão. Num Postgres sem contrib, o upgrade head não falha nem impede o boot: a extensão
e o índice ficam ausentes, mas a aplicação sobe. Em produção (postgres:16-alpine) a extensão existe.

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
from sqlalchemy import text

revision = "0058"
down_revision = "0057"
branch_labels = None
depends_on = None


def _trgm_disponivel() -> bool:
    """Tenta criar a extensão pg_trgm. Retorna True se disponível, False se não puder ser criada.
    Usa SAVEPOINT para não abortar a transação quando a extensão não existe ou não há permissão."""
    conn = op.get_bind()
    conn.execute(text("SAVEPOINT sigpmf_trgm_0058"))
    try:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        conn.execute(text("RELEASE SAVEPOINT sigpmf_trgm_0058"))
        return True
    except Exception:
        conn.execute(text("ROLLBACK TO SAVEPOINT sigpmf_trgm_0058"))
        return False


def upgrade() -> None:
    # Tenta criar extensão; se não disponível, upgrade prossegue sem índice GIN
    if _trgm_disponivel():
        # Índice GIN para busca ILIKE '%termo%' em gold.cidadao_sistemas.nome
        # Sem CONCURRENTLY: criação rápida (<10s) no boot, antes do tráfego (ver docstring)
        op.execute(
            "CREATE INDEX IF NOT EXISTS idx_cidadao_sistemas_nome_gin "
            "ON gold.cidadao_sistemas USING gin (nome gin_trgm_ops)"
        )


def downgrade() -> None:
    # Remove o índice (IF EXISTS para caso não tenha sido criado), mantém a extensão e os dados
    op.execute("DROP INDEX IF EXISTS gold.idx_cidadao_sistemas_nome_gin")

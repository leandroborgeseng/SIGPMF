"""Alvo de estatística da coluna bronze.registros.tabela e índice parcial de pes_id.

Aditiva e idempotente. Não apaga linha e não recalcula estatísticas de tabela
permanente: o ALTER só grava o alvo 1000. O recálculo fica para a operação
(o TL pede ao Leandro).

A coluna tabela tem 32 valores e a lista de mais comuns cabe 21. As tabelas
CORESSO ficam de fora e o filtro cai na seletividade padrão. O alvo 1000 passa
a valer no próximo recálculo operacional.

O índice parcial em lower(dados->>'pes_id') cobre PES_Pessoa e
PES_PessoaDocumento fora de quarentena. O passo de filiação não depende dele
para o hash join: a junção é igualdade em tabela temporária. A construção lê
a tabela inteira (cerca de 68,8 milhões de linhas) e indexa só o subconjunto
CORESSO dessas duas tabelas, na ordem de centenas de milhares de pessoas e
dezenas de milhares de documentos. CONCURRENTLY corre fora da transação do
Alembic, via autocommit_block, e não segura a escrita durante a construção.
Se o servidor recusar o modo concorrente, o índice nasce na transação: a
escrita em bronze.registros espera o fim (a leitura segue).

Revision ID: 0053
Revises: 0052
"""
from alembic import op

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None

_INDICE = (
    "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_bronze_registros_coresso_pes_id "
    "ON bronze.registros ((lower(dados->>'pes_id'))) "
    "WHERE sistema_origem = 'CORESSO' "
    "AND tabela IN ('PES_Pessoa', 'PES_PessoaDocumento') "
    "AND quarentena IS NULL"
)


def _indice_concorrente(sql: str) -> None:
    """Tenta o índice fora da transação. Se o Postgres recusar, cria na transação corrente."""
    ctx = op.get_context()
    try:
        with ctx.autocommit_block():
            op.execute("SET lock_timeout = '120s'")
            op.execute(sql)
    except Exception:
        op.execute(sql.replace(" CONCURRENTLY", "", 1))


def upgrade() -> None:
    op.execute("ALTER TABLE bronze.registros ALTER COLUMN tabela SET STATISTICS 1000")
    _indice_concorrente(_INDICE)


def downgrade() -> None:
    # Aditiva: reaplicar o upgrade é seguro (SET STATISTICS de novo e IF NOT EXISTS).
    pass

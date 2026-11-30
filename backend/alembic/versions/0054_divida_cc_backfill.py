"""Backfill da conta corrente da dívida: coluna JSON no checkpoint. Aditiva e idempotente.

Guarda o cursor da PK (data + chave) e o fim exclusivo da fatia mensal. Não apaga linha,
não zera checkpoint e não cria índice que trave a bronze inteira: o índice parcial da conta
corrente é CONCURRENTLY e, se o servidor recusar, a carga segue sem ele (a busca do ponto
de partida continua correta, só mais lenta).

Revision ID: 0054
Revises: 0053
"""
from alembic import op

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None

_INDICE = (
    "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_bronze_registros_divida_cc_origem "
    "ON bronze.registros (atualizado_origem_em DESC) "
    "WHERE sistema_origem = 'DIVIDA' AND tabela = 'Divida_Conta_Corrente' AND quarentena IS NULL"
)


def _indice_concorrente(sql: str) -> None:
    """Tenta fora da transação. Se o Postgres recusar, não cria na transação: em produção a tabela
    é grande e um índice bloqueante seguraria a escrita. A coluna do checkpoint já basta para retomar."""
    ctx = op.get_context()
    try:
        with ctx.autocommit_block():
            op.execute("SET lock_timeout = '120s'")
            op.execute(sql)
    except Exception:
        return


def upgrade() -> None:
    op.execute("ALTER TABLE controle.checkpoints_carga ADD COLUMN IF NOT EXISTS backfill jsonb")
    _indice_concorrente(_INDICE)


def downgrade() -> None:
    # Sem DROP: a revisão só acrescenta. Reverter o código não apaga o checkpoint já gravado.
    pass

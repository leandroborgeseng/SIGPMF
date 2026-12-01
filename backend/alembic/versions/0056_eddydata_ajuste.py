"""Campos reais do empenho e do contrato, e prata da reserva de dotação. Só adiciona.

A reserva não tem contrato nem favorecido: o vínculo fica no processo e na licitação.
Anulação de empenho entra como valor negativo, na mesma tabela.

Revision ID: 0056
Revises: 0055
"""
import sqlalchemy as sa
from alembic import op

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None

V = sa.Numeric(18, 2)
S = "silver"


def _s(n: int):
    return sa.String(n)


def _quando():
    return sa.Column("atualizado_em", sa.DateTime(timezone=True), server_default=sa.func.now())


def _id_amb():
    return [
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("id_origem", _s(40), nullable=False),
        sa.Column("ambiente", _s(20), nullable=False),
    ]


def _coluna(tabela: str, nome: str, tipo: str) -> None:
    # Reaplicar a 0056 (downgrade é no-op) não pode falhar se a coluna já existe.
    op.execute(f"ALTER TABLE {S}.{tabela} ADD COLUMN IF NOT EXISTS {nome} {tipo}")


def upgrade() -> None:
    _coluna("eddy_empenho", "processo", "VARCHAR(80)")
    _coluna("eddy_empenho", "contrato_id", "VARCHAR(40)")
    _coluna("eddy_empenho", "historico", "VARCHAR(500)")
    _coluna("eddy_empenho", "tipo_empenho", "VARCHAR(20)")
    _coluna("eddy_contrato", "fornecedor_id", "VARCHAR(40)")
    _coluna("eddy_contrato", "processo", "VARCHAR(80)")
    _coluna("eddy_contrato", "licitacao_id", "VARCHAR(40)")
    op.create_table(
        "eddy_reserva", *_id_amb(),
        sa.Column("processo", _s(80)), sa.Column("licitacao_id", _s(40)),
        sa.Column("orgao_id", _s(40)), sa.Column("exercicio_id", _s(40)),
        sa.Column("tipo_reserva", _s(20)), sa.Column("ativo", sa.Boolean()),
        sa.Column("data", sa.Date()), sa.Column("ano", sa.Integer()), _quando(),
        sa.UniqueConstraint("id_origem", "ambiente", name="uq_eddy_reserva"),
        schema=S, if_not_exists=True)
    op.create_table(
        "eddy_reserva_item", *_id_amb(),
        sa.Column("reserva_id", _s(40)), sa.Column("ficha_id", _s(40)),
        sa.Column("valor_reservado", V), sa.Column("data_reserva", sa.Date()),
        sa.Column("ano", sa.Integer()), _quando(),
        sa.UniqueConstraint("id_origem", "ambiente", name="uq_eddy_reserva_item"),
        schema=S, if_not_exists=True)
    op.create_table(
        "eddy_reserva_estorno", *_id_amb(),
        sa.Column("reserva_item_id", _s(40)), sa.Column("valor_estorno", V),
        sa.Column("data_estorno", sa.Date()), _quando(),
        sa.UniqueConstraint("id_origem", "ambiente", name="uq_eddy_reserva_estorno"),
        schema=S, if_not_exists=True)


def downgrade() -> None:
    pass

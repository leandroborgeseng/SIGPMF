"""Prata Eddydata, catálogo e agenda diária desligada. Só adiciona.

A head de origin/main em 30/11/2026 é 0054_divida_cc_backfill (revisa 0053).
O PR 101 não reserva 0055: o arquivo naquele branch é 0053_sei_revisao_interessado.py.
Nenhum branch aberto consultado tinha 0055. Por isso esta revisão é 0055, não 0056.

A agenda nasce em 06:10 com ativo falso. A janela padrão termina às 06:00, então
06:10 continua fora dela até a janela passar a incluir esse minuto.

Revision ID: 0055
Revises: 0054
"""
import sqlalchemy as sa
from alembic import op

revision = "0055"
down_revision = "0054"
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


def upgrade() -> None:
    from app.catalogo.bases import semeia
    semeia(op.get_bind())
    op.create_table(
        "eddy_unidade", *_id_amb(),
        sa.Column("codigo", _s(40)), sa.Column("nome", _s(200)), sa.Column("tipo", _s(20)),
        sa.Column("ativo", sa.Boolean()), _quando(),
        sa.UniqueConstraint("id_origem", "ambiente", name="uq_eddy_unidade"),
        schema=S, if_not_exists=True)
    op.create_table(
        "eddy_depara_unidade",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("unidade_id_origem", _s(40), nullable=False),
        sa.Column("secretaria", _s(200), nullable=False), _quando(),
        sa.UniqueConstraint("unidade_id_origem", name="uq_eddy_depara_unidade"),
        schema=S, if_not_exists=True)
    def _valor():
        return [
            sa.Column("numero", _s(80)), sa.Column("valor", V), sa.Column("data", sa.Date()),
            sa.Column("ano", sa.Integer()), sa.Column("favorecido_id", _s(40)),
            sa.Column("orgao_id", _s(40)), sa.Column("exercicio_id", _s(40)), _quando(),
        ]
    op.create_table(
        "eddy_empenho", *_id_amb(), *_valor(),
        sa.Column("ficha_id", _s(40)), sa.Column("unidade_id", _s(40)),
        sa.UniqueConstraint("id_origem", "ambiente", name="uq_eddy_empenho"),
        schema=S, if_not_exists=True)
    op.create_index("ix_eddy_empenho_ano", "eddy_empenho", ["ano"], schema=S, if_not_exists=True)
    op.create_table(
        "eddy_liquidacao", *_id_amb(), *_valor(),
        sa.Column("empenho_id", _s(40)), sa.Column("unidade_id", _s(40)),
        sa.UniqueConstraint("id_origem", "ambiente", name="uq_eddy_liquidacao"),
        schema=S, if_not_exists=True)
    op.create_index("ix_eddy_liquidacao_ano", "eddy_liquidacao", ["ano"], schema=S, if_not_exists=True)
    op.create_table(
        "eddy_pagamento", *_id_amb(), *_valor(),
        sa.Column("liquidacao_id", _s(40)), sa.Column("unidade_id", _s(40)),
        sa.UniqueConstraint("id_origem", "ambiente", name="uq_eddy_pagamento"),
        schema=S, if_not_exists=True)
    op.create_index("ix_eddy_pagamento_ano", "eddy_pagamento", ["ano"], schema=S, if_not_exists=True)
    op.create_table(
        "eddy_contrato", *_id_amb(),
        sa.Column("numero", _s(80)), sa.Column("objeto", _s(500)), sa.Column("valor", V),
        sa.Column("vigencia_inicio", sa.Date()), sa.Column("vigencia_fim", sa.Date()),
        sa.Column("favorecido_id", _s(40)), sa.Column("aditivos", sa.Integer()),
        sa.Column("fiscal", _s(200)), _quando(),
        sa.UniqueConstraint("id_origem", "ambiente", name="uq_eddy_contrato"),
        schema=S, if_not_exists=True)
    op.create_index("ix_eddy_contrato_fim", "eddy_contrato", ["vigencia_fim"], schema=S, if_not_exists=True)
    op.create_table(
        "eddy_convenio", *_id_amb(),
        sa.Column("numero", _s(80)), sa.Column("objeto", _s(500)), sa.Column("valor", V),
        sa.Column("vigencia_inicio", sa.Date()), sa.Column("vigencia_fim", sa.Date()),
        sa.Column("favorecido_id", _s(40)), _quando(),
        sa.UniqueConstraint("id_origem", "ambiente", name="uq_eddy_convenio"),
        schema=S, if_not_exists=True)
    op.create_table(
        "eddy_emenda", *_id_amb(),
        sa.Column("numero", _s(80)), sa.Column("autor", _s(200)), sa.Column("objeto", _s(500)),
        sa.Column("valor", V), sa.Column("ano", sa.Integer()), _quando(),
        sa.UniqueConstraint("id_origem", "ambiente", name="uq_eddy_emenda"),
        schema=S, if_not_exists=True)
    op.create_table(
        "eddy_favorecido", *_id_amb(),
        sa.Column("nome", _s(200)), sa.Column("documento", _s(20)), sa.Column("tipo", _s(2)), _quando(),
        sa.UniqueConstraint("id_origem", "ambiente", name="uq_eddy_favorecido"),
        schema=S, if_not_exists=True)
    op.create_table(
        "eddy_ficha", *_id_amb(),
        sa.Column("codigo", _s(80)), sa.Column("descricao", _s(300)), sa.Column("valor", V),
        sa.Column("unidade_id", _s(40)), sa.Column("orgao_id", _s(40)),
        sa.Column("exercicio_id", _s(40)), sa.Column("ano", sa.Integer()), _quando(),
        sa.UniqueConstraint("id_origem", "ambiente", name="uq_eddy_ficha"),
        schema=S, if_not_exists=True)
    op.create_index("ix_eddy_ficha_ano", "eddy_ficha", ["ano"], schema=S, if_not_exists=True)
    op.execute("""
        INSERT INTO controle.agendamentos (conector, horario, ativo, ordem)
        VALUES ('eddydata', '06:10', false, 12)
        ON CONFLICT (conector) DO NOTHING
    """)


def downgrade() -> None:
    pass

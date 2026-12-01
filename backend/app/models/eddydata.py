"""Prata do administrativo Eddydata. Sem CPF cru, sem saúde e sem folha.

O de-para unidade → secretaria é editável na tela. A carga não apaga linha.
"""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, Date, DateTime, Index, Integer, Numeric, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

V = Numeric(18, 2)


class EddyUnidade(Base):
    __tablename__ = "eddy_unidade"
    __table_args__ = (UniqueConstraint("id_origem", "ambiente", name="uq_eddy_unidade"), {"schema": "silver"})
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    id_origem: Mapped[str] = mapped_column(String(40))
    ambiente: Mapped[str] = mapped_column(String(20))
    codigo: Mapped[str | None] = mapped_column(String(40))
    nome: Mapped[str | None] = mapped_column(String(200))
    tipo: Mapped[str | None] = mapped_column(String(20))
    ativo: Mapped[bool | None] = mapped_column(Boolean)
    atualizado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EddyDeparaUnidade(Base):
    __tablename__ = "eddy_depara_unidade"
    __table_args__ = (UniqueConstraint("unidade_id_origem", name="uq_eddy_depara_unidade"), {"schema": "silver"})
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    unidade_id_origem: Mapped[str] = mapped_column(String(40))
    secretaria: Mapped[str] = mapped_column(String(200))
    atualizado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EddyEmpenho(Base):
    __tablename__ = "eddy_empenho"
    __table_args__ = (
        UniqueConstraint("id_origem", "ambiente", name="uq_eddy_empenho"),
        Index("ix_eddy_empenho_ano", "ano"),
        {"schema": "silver"},
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    id_origem: Mapped[str] = mapped_column(String(40))
    ambiente: Mapped[str] = mapped_column(String(20))
    numero: Mapped[str | None] = mapped_column(String(80))
    valor: Mapped[Decimal | None] = mapped_column(V)
    data: Mapped[date | None] = mapped_column(Date)
    ano: Mapped[int | None] = mapped_column(Integer)
    ficha_id: Mapped[str | None] = mapped_column(String(40))
    unidade_id: Mapped[str | None] = mapped_column(String(40))
    favorecido_id: Mapped[str | None] = mapped_column(String(40))
    orgao_id: Mapped[str | None] = mapped_column(String(40))
    exercicio_id: Mapped[str | None] = mapped_column(String(40))
    processo: Mapped[str | None] = mapped_column(String(80))
    contrato_id: Mapped[str | None] = mapped_column(String(40))
    historico: Mapped[str | None] = mapped_column(String(500))
    tipo_empenho: Mapped[str | None] = mapped_column(String(20))
    atualizado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EddyLiquidacao(Base):
    __tablename__ = "eddy_liquidacao"
    __table_args__ = (
        UniqueConstraint("id_origem", "ambiente", name="uq_eddy_liquidacao"),
        Index("ix_eddy_liquidacao_ano", "ano"),
        {"schema": "silver"},
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    id_origem: Mapped[str] = mapped_column(String(40))
    ambiente: Mapped[str] = mapped_column(String(20))
    numero: Mapped[str | None] = mapped_column(String(80))
    valor: Mapped[Decimal | None] = mapped_column(V)
    data: Mapped[date | None] = mapped_column(Date)
    ano: Mapped[int | None] = mapped_column(Integer)
    empenho_id: Mapped[str | None] = mapped_column(String(40))
    unidade_id: Mapped[str | None] = mapped_column(String(40))
    favorecido_id: Mapped[str | None] = mapped_column(String(40))
    orgao_id: Mapped[str | None] = mapped_column(String(40))
    exercicio_id: Mapped[str | None] = mapped_column(String(40))
    atualizado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EddyPagamento(Base):
    __tablename__ = "eddy_pagamento"
    __table_args__ = (
        UniqueConstraint("id_origem", "ambiente", name="uq_eddy_pagamento"),
        Index("ix_eddy_pagamento_ano", "ano"),
        {"schema": "silver"},
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    id_origem: Mapped[str] = mapped_column(String(40))
    ambiente: Mapped[str] = mapped_column(String(20))
    numero: Mapped[str | None] = mapped_column(String(80))
    valor: Mapped[Decimal | None] = mapped_column(V)
    data: Mapped[date | None] = mapped_column(Date)
    ano: Mapped[int | None] = mapped_column(Integer)
    liquidacao_id: Mapped[str | None] = mapped_column(String(40))
    unidade_id: Mapped[str | None] = mapped_column(String(40))
    favorecido_id: Mapped[str | None] = mapped_column(String(40))
    orgao_id: Mapped[str | None] = mapped_column(String(40))
    exercicio_id: Mapped[str | None] = mapped_column(String(40))
    atualizado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EddyContrato(Base):
    __tablename__ = "eddy_contrato"
    __table_args__ = (
        UniqueConstraint("id_origem", "ambiente", name="uq_eddy_contrato"),
        Index("ix_eddy_contrato_fim", "vigencia_fim"),
        {"schema": "silver"},
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    id_origem: Mapped[str] = mapped_column(String(40))
    ambiente: Mapped[str] = mapped_column(String(20))
    numero: Mapped[str | None] = mapped_column(String(80))
    objeto: Mapped[str | None] = mapped_column(String(500))
    valor: Mapped[Decimal | None] = mapped_column(V)
    vigencia_inicio: Mapped[date | None] = mapped_column(Date)
    vigencia_fim: Mapped[date | None] = mapped_column(Date)
    favorecido_id: Mapped[str | None] = mapped_column(String(40))
    fornecedor_id: Mapped[str | None] = mapped_column(String(40))
    processo: Mapped[str | None] = mapped_column(String(80))
    licitacao_id: Mapped[str | None] = mapped_column(String(40))
    aditivos: Mapped[int | None] = mapped_column(Integer)
    fiscal: Mapped[str | None] = mapped_column(String(200))
    atualizado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EddyConvenio(Base):
    __tablename__ = "eddy_convenio"
    __table_args__ = (UniqueConstraint("id_origem", "ambiente", name="uq_eddy_convenio"), {"schema": "silver"})
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    id_origem: Mapped[str] = mapped_column(String(40))
    ambiente: Mapped[str] = mapped_column(String(20))
    numero: Mapped[str | None] = mapped_column(String(80))
    objeto: Mapped[str | None] = mapped_column(String(500))
    valor: Mapped[Decimal | None] = mapped_column(V)
    vigencia_inicio: Mapped[date | None] = mapped_column(Date)
    vigencia_fim: Mapped[date | None] = mapped_column(Date)
    favorecido_id: Mapped[str | None] = mapped_column(String(40))
    atualizado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EddyEmenda(Base):
    __tablename__ = "eddy_emenda"
    __table_args__ = (UniqueConstraint("id_origem", "ambiente", name="uq_eddy_emenda"), {"schema": "silver"})
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    id_origem: Mapped[str] = mapped_column(String(40))
    ambiente: Mapped[str] = mapped_column(String(20))
    numero: Mapped[str | None] = mapped_column(String(80))
    autor: Mapped[str | None] = mapped_column(String(200))
    objeto: Mapped[str | None] = mapped_column(String(500))
    valor: Mapped[Decimal | None] = mapped_column(V)
    ano: Mapped[int | None] = mapped_column(Integer)
    atualizado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EddyFavorecido(Base):
    __tablename__ = "eddy_favorecido"
    __table_args__ = (UniqueConstraint("id_origem", "ambiente", name="uq_eddy_favorecido"), {"schema": "silver"})
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    id_origem: Mapped[str] = mapped_column(String(40))
    ambiente: Mapped[str] = mapped_column(String(20))
    nome: Mapped[str | None] = mapped_column(String(200))
    documento: Mapped[str | None] = mapped_column(String(20))
    tipo: Mapped[str | None] = mapped_column(String(2))
    atualizado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EddyFicha(Base):
    __tablename__ = "eddy_ficha"
    __table_args__ = (
        UniqueConstraint("id_origem", "ambiente", name="uq_eddy_ficha"),
        Index("ix_eddy_ficha_ano", "ano"),
        {"schema": "silver"},
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    id_origem: Mapped[str] = mapped_column(String(40))
    ambiente: Mapped[str] = mapped_column(String(20))
    codigo: Mapped[str | None] = mapped_column(String(80))
    descricao: Mapped[str | None] = mapped_column(String(300))
    valor: Mapped[Decimal | None] = mapped_column(V)
    unidade_id: Mapped[str | None] = mapped_column(String(40))
    orgao_id: Mapped[str | None] = mapped_column(String(40))
    exercicio_id: Mapped[str | None] = mapped_column(String(40))
    ano: Mapped[int | None] = mapped_column(Integer)
    atualizado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EddyReserva(Base):
    """Reserva de dotação. Não tem contrato_id nem favorecido: o vínculo é processo/licitação."""

    __tablename__ = "eddy_reserva"
    __table_args__ = (UniqueConstraint("id_origem", "ambiente", name="uq_eddy_reserva"), {"schema": "silver"})
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    id_origem: Mapped[str] = mapped_column(String(40))
    ambiente: Mapped[str] = mapped_column(String(20))
    processo: Mapped[str | None] = mapped_column(String(80))
    licitacao_id: Mapped[str | None] = mapped_column(String(40))
    orgao_id: Mapped[str | None] = mapped_column(String(40))
    exercicio_id: Mapped[str | None] = mapped_column(String(40))
    tipo_reserva: Mapped[str | None] = mapped_column(String(20))
    ativo: Mapped[bool | None] = mapped_column(Boolean)
    data: Mapped[date | None] = mapped_column(Date)
    ano: Mapped[int | None] = mapped_column(Integer)
    atualizado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EddyReservaItem(Base):
    __tablename__ = "eddy_reserva_item"
    __table_args__ = (UniqueConstraint("id_origem", "ambiente", name="uq_eddy_reserva_item"), {"schema": "silver"})
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    id_origem: Mapped[str] = mapped_column(String(40))
    ambiente: Mapped[str] = mapped_column(String(20))
    reserva_id: Mapped[str | None] = mapped_column(String(40))
    ficha_id: Mapped[str | None] = mapped_column(String(40))
    valor_reservado: Mapped[Decimal | None] = mapped_column(V)
    data_reserva: Mapped[date | None] = mapped_column(Date)
    ano: Mapped[int | None] = mapped_column(Integer)
    atualizado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EddyReservaEstorno(Base):
    __tablename__ = "eddy_reserva_estorno"
    __table_args__ = (UniqueConstraint("id_origem", "ambiente", name="uq_eddy_reserva_estorno"), {"schema": "silver"})
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    id_origem: Mapped[str] = mapped_column(String(40))
    ambiente: Mapped[str] = mapped_column(String(20))
    reserva_item_id: Mapped[str | None] = mapped_column(String(40))
    valor_estorno: Mapped[Decimal | None] = mapped_column(V)
    data_estorno: Mapped[date | None] = mapped_column(Date)
    atualizado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())

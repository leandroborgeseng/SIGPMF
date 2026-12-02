"""Projeta a bronze EDDYDATA na prata. Não cria cidadão e não apaga linha."""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.connectors.eddydata.prata import mascara_cpf
from app.models.camadas import RegistroBronze
from app.models.eddydata import (
    EddyContrato,
    EddyConvenio,
    EddyEmenda,
    EddyEmpenho,
    EddyFavorecido,
    EddyFicha,
    EddyLiquidacao,
    EddyPagamento,
    EddyReserva,
    EddyReservaEstorno,
    EddyReservaItem,
    EddyUnidade,
)

_DATAS = {"data", "vigencia_inicio", "vigencia_fim", "data_reserva", "data_estorno"}
_NUMS = {"valor", "valor_reservado", "valor_estorno"}
_INTS = {"ano", "aditivos"}


def _dia(v) -> date | None:
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    if isinstance(v, str) and len(v) >= 10:
        try:
            return date.fromisoformat(v[:10])
        except ValueError:
            return None
    return None


def _dec(v) -> Decimal | None:
    if v is None or v == "":
        return None
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None


def _int(v) -> int | None:
    if isinstance(v, bool) or v is None or v == "":
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _conv(coluna: str, v):
    if coluna in _DATAS:
        return _dia(v)
    if coluna in _NUMS:
        return _dec(v)
    if coluna in _INTS:
        return _int(v)
    if coluna == "ativo":
        return v if isinstance(v, bool) else None
    if v is None:
        return None
    return str(v)[:500]


def _ultimas(db: Session, tabela: str):
    rows = db.scalars(select(RegistroBronze).where(
        RegistroBronze.sistema_origem == "EDDYDATA", RegistroBronze.tabela == tabela,
        RegistroBronze.quarentena.is_(None)).order_by(RegistroBronze.id))
    ultimo = {}
    for r in rows:
        ultimo[(r.id_origem, r.ambiente_origem)] = r
    return ultimo.values()


def _upsert(db: Session, modelo, valores: dict, constraint: str) -> None:
    stmt = pg_insert(modelo).values(**valores)
    campos = {k: stmt.excluded[k] for k in valores if k not in ("id_origem", "ambiente")}
    db.execute(stmt.on_conflict_do_update(constraint=constraint, set_=campos))


_MAPA = (
    ("unidades", EddyUnidade, ("codigo", "nome", "tipo", "ativo"), "uq_eddy_unidade"),
    ("empenhos", EddyEmpenho, ("numero", "valor", "data", "ano", "ficha_id", "unidade_id", "favorecido_id",
                               "orgao_id", "exercicio_id", "processo", "contrato_id", "historico", "tipo_empenho"),
     "uq_eddy_empenho"),
    ("liquidacoes", EddyLiquidacao, ("numero", "valor", "data", "ano", "empenho_id", "unidade_id", "favorecido_id",
                                     "orgao_id", "exercicio_id"), "uq_eddy_liquidacao"),
    ("pagamentos", EddyPagamento, ("numero", "valor", "data", "ano", "liquidacao_id", "unidade_id", "favorecido_id",
                                   "orgao_id", "exercicio_id"), "uq_eddy_pagamento"),
    ("contratos", EddyContrato, ("numero", "objeto", "valor", "vigencia_inicio", "vigencia_fim", "favorecido_id",
                                 "fornecedor_id", "processo", "licitacao_id", "aditivos", "fiscal"), "uq_eddy_contrato"),
    ("convenios", EddyConvenio, ("numero", "objeto", "valor", "vigencia_inicio", "vigencia_fim", "favorecido_id"),
     "uq_eddy_convenio"),
    ("emenda-parlamentars", EddyEmenda, ("numero", "autor", "objeto", "valor", "ano"), "uq_eddy_emenda"),
    ("favorecidos", EddyFavorecido, ("nome", "documento", "tipo"), "uq_eddy_favorecido"),
    ("fichas-despesa", EddyFicha, ("codigo", "descricao", "valor", "unidade_id", "orgao_id", "exercicio_id", "ano"),
     "uq_eddy_ficha"),
    ("reservas-dotacao", EddyReserva, ("processo", "licitacao_id", "orgao_id", "exercicio_id", "tipo_reserva",
                                       "ativo", "data", "ano"), "uq_eddy_reserva"),
    ("reserva-dotacao-itens", EddyReservaItem, ("reserva_id", "ficha_id", "valor_reservado", "data_reserva", "ano"),
     "uq_eddy_reserva_item"),
    ("reserva-dotacao-estornos", EddyReservaEstorno, ("reserva_item_id", "valor_estorno", "data_estorno"),
     "uq_eddy_reserva_estorno"),
)


def projetar(db: Session) -> dict[str, int]:
    """Upsert a partir da bronze. Pessoa física permanece com o documento mascarado."""
    n = 0
    for tabela, modelo, campos, constraint in _MAPA:
        for r in _ultimas(db, tabela):
            d = r.dados or {}
            if d.get("id") in (None, ""):
                continue
            valores = {"id_origem": str(d["id"])[:40], "ambiente": (r.ambiente_origem or "producao")[:20]}
            for c in campos:
                valores[c] = _conv(c, d.get(c))
            if tabela == "favorecidos" and valores.get("tipo") == "PF":
                doc = valores.get("documento") or ""
                if isinstance(doc, str) and doc.isdigit() and len(doc) == 11:
                    valores["documento"] = mascara_cpf(doc)
            _upsert(db, modelo, valores, constraint)
            n += 1
    db.flush()
    return {"linhas": n}

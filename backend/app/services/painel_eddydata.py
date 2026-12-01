"""Ouro de leitura do administrativo: execução por secretaria, contratos e convênios.

Pessoa física aparece como rótulo, sem nome e sem documento. Nada é lido na Eddydata.
"""
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.gold.procedencia import carimbo
from app.models.eddydata import (
    EddyContrato,
    EddyConvenio,
    EddyDeparaUnidade,
    EddyEmenda,
    EddyEmpenho,
    EddyFavorecido,
    EddyFicha,
    EddyLiquidacao,
    EddyPagamento,
    EddyUnidade,
)

_Q = Decimal("0.01")
_ZERO = Decimal("0")


def _din(v) -> str:
    return format((v or _ZERO).quantize(_Q), "f")


def _mesmo_dia(hoje: date, ano: int) -> date:
    try:
        return hoje.replace(year=ano)
    except ValueError:
        return hoje.replace(year=ano, day=28)


def _no_periodo(dia: date | None, ano: int, hoje: date) -> bool:
    return dia is not None and dia.year == ano and dia <= _mesmo_dia(hoje, ano)


def _rotulo_periodo(hoje: date, ano: int) -> str:
    meses = ("jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez")
    if hoje.month == 1:
        return f"jan/{ano}"
    return f"jan–{meses[hoje.month - 1]}/{ano}"


def _nomes(db: Session) -> tuple[dict, dict]:
    unidades = {(u.id_origem, u.ambiente): u.nome for u in db.scalars(select(EddyUnidade))}
    deparas = {d.unidade_id_origem: d.secretaria for d in db.scalars(select(EddyDeparaUnidade))}
    return unidades, deparas


def _secretaria(unidades, deparas, unidade_id, ambiente) -> str:
    if unidade_id and deparas.get(unidade_id):
        return deparas[unidade_id]
    nome = unidades.get((unidade_id, ambiente))
    return nome or "Sem secretaria"


def _faixa(fim: date, hoje: date) -> tuple[int, str] | None:
    dias = (fim - hoje).days
    if -90 <= dias < 0:
        return dias, "atrasado"
    if 0 <= dias <= 30:
        return dias, "30"
    if dias <= 60:
        return dias, "60"
    if dias <= 90:
        return dias, "90"
    return None


def _rotulo_favorecido(fav: EddyFavorecido | None) -> str | None:
    if fav is None:
        return None
    if fav.tipo == "PF":
        return "pessoa física"
    return fav.nome


def painel(db: Session, hoje: date | None = None, ambiente: str | None = None) -> dict:
    hoje = hoje or date.today()
    unidades, deparas = _nomes(db)
    ano, anterior = hoje.year, hoje.year - 1

    def _filtra(modelo):
        q = select(modelo)
        if ambiente:
            q = q.where(modelo.ambiente == ambiente)
        return db.scalars(q)

    grupos: dict[str, dict] = {}

    def _g(nome: str) -> dict:
        return grupos.setdefault(nome, {
            "secretaria": nome,
            "orcado": _ZERO, "empenhado": _ZERO, "liquidado": _ZERO, "pago": _ZERO,
            "orcado_anterior": _ZERO, "empenhado_anterior": _ZERO, "liquidado_anterior": _ZERO,
            "pago_anterior": _ZERO,
        })

    for f in _filtra(EddyFicha):
        g = _g(_secretaria(unidades, deparas, f.unidade_id, f.ambiente))
        if f.ano == ano:
            g["orcado"] += f.valor or _ZERO
        elif f.ano == anterior:
            g["orcado_anterior"] += f.valor or _ZERO
    for modelo, chave in ((EddyEmpenho, "empenhado"), (EddyLiquidacao, "liquidado"), (EddyPagamento, "pago")):
        for row in _filtra(modelo):
            g = _g(_secretaria(unidades, deparas, row.unidade_id, row.ambiente))
            if _no_periodo(row.data, ano, hoje):
                g[chave] += row.valor or _ZERO
            elif _no_periodo(row.data, anterior, hoje):
                g[chave + "_anterior"] += row.valor or _ZERO

    por = []
    for g in sorted(grupos.values(), key=lambda x: x["secretaria"]):
        por.append({
            "secretaria": g["secretaria"],
            "orcado": _din(g["orcado"]), "empenhado": _din(g["empenhado"]),
            "liquidado": _din(g["liquidado"]), "pago": _din(g["pago"]),
            "anterior": {
                "orcado": _din(g["orcado_anterior"]), "empenhado": _din(g["empenhado_anterior"]),
                "liquidado": _din(g["liquidado_anterior"]), "pago": _din(g["pago_anterior"]),
            },
        })

    favs = {(f.id_origem, f.ambiente): f for f in _filtra(EddyFavorecido)}
    contratos = []
    for c in _filtra(EddyContrato):
        if c.vigencia_fim is None:
            continue
        achado = _faixa(c.vigencia_fim, hoje)
        if achado is None:
            continue
        dias, faixa = achado
        contratos.append({
            "numero": c.numero, "objeto": c.objeto, "vigencia_fim": c.vigencia_fim.isoformat(),
            "dias": dias, "faixa": faixa, "valor": _din(c.valor),
            "favorecido": _rotulo_favorecido(favs.get((c.fornecedor_id or c.favorecido_id, c.ambiente))),
        })
    contratos.sort(key=lambda x: x["vigencia_fim"])

    def _lista(modelo, extra):
        saida = []
        for row in _filtra(modelo):
            item = {"numero": row.numero, "objeto": row.objeto, "valor": _din(row.valor), **extra(row)}
            saida.append(item)
        return saida

    emendas = _lista(EddyEmenda, lambda r: {"autor": r.autor, "ano": r.ano})
    convenios = _lista(EddyConvenio, lambda r: {
        "vigencia_fim": r.vigencia_fim.isoformat() if r.vigencia_fim else None,
        "favorecido": _rotulo_favorecido(favs.get((r.favorecido_id, r.ambiente))),
    })
    quando = db.scalar(select(func.max(EddyEmpenho.atualizado_em)))
    vazio = not por and not contratos and not emendas and not convenios
    return {
        "ano": ano,
        "ate": hoje.isoformat(),
        "periodo": _rotulo_periodo(hoje, ano),
        "periodo_anterior": _rotulo_periodo(hoje, anterior),
        "por_secretaria": por,
        "contratos": contratos,
        "emendas": emendas,
        "convenios": convenios,
        "vazio": vazio,
        "procedencia": carimbo("EDDYDATA", quando),
    }

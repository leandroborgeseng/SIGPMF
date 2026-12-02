"""Faixa pública dos lançamentos do Financeiro.

O exercício e o vencimento fora da faixa continuam na bronze e na prata, sem correção automática.
Cubo, KPIs do painel tributário, a ficha e a conta pública do portal só leem o que passa nestas funções.
"""
from datetime import date

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.models.camadas import EmpresaSil, Lancamento

EXERCICIO_MIN = 1990
VENCIMENTO_MIN = 1990
FOLGA_EXERCICIO = 5
FOLGA_VENCIMENTO = 10

# Mesma regra de filtro_publico, avaliada na hora da consulta do cubo (current_date).
SQL_PUBLICO = (
    "l.exercicio BETWEEN 1990 AND (EXTRACT(YEAR FROM current_date)::int + 5) "
    "AND (l.vencimento IS NULL OR EXTRACT(YEAR FROM l.vencimento)::int "
    "BETWEEN 1990 AND (EXTRACT(YEAR FROM current_date)::int + 10))"
)


def _ano(hoje: date | None) -> int:
    return (hoje or date.today()).year


def exercicio_valido(exercicio: int | None, hoje: date | None = None) -> bool:
    if exercicio is None:
        return False
    ano = _ano(hoje)
    return EXERCICIO_MIN <= int(exercicio) <= ano + FOLGA_EXERCICIO


def vencimento_valido(vencimento, hoje: date | None = None) -> bool:
    """Vencimento vazio não é data fora da faixa: a linha segue se o exercício for válido."""
    if vencimento is None:
        return True
    ano_v = getattr(vencimento, "year", None)
    if ano_v is None:
        return False
    ano = _ano(hoje)
    return VENCIMENTO_MIN <= int(ano_v) <= ano + FOLGA_VENCIMENTO


def _teto_exercicio(hoje: date | None):
    return _ano(hoje) + FOLGA_EXERCICIO


def _teto_vencimento(hoje: date | None):
    return _ano(hoje) + FOLGA_VENCIMENTO


def fora_exercicio(hoje: date | None = None):
    teto = _teto_exercicio(hoje)
    return or_(Lancamento.exercicio < EXERCICIO_MIN, Lancamento.exercicio > teto)


def fora_vencimento(hoje: date | None = None):
    teto = _teto_vencimento(hoje)
    ano = func.extract("year", Lancamento.vencimento)
    return and_(Lancamento.vencimento.is_not(None), or_(ano < VENCIMENTO_MIN, ano > teto))


def filtro_publico(hoje: date | None = None):
    teto_ex = _teto_exercicio(hoje)
    teto_v = _teto_vencimento(hoje)
    ano = func.extract("year", Lancamento.vencimento)
    return and_(
        Lancamento.exercicio.between(EXERCICIO_MIN, teto_ex),
        or_(Lancamento.vencimento.is_(None), and_(ano >= VENCIMENTO_MIN, ano <= teto_v)),
    )


def nome_tributo(codigo: str | None) -> str:
    from app.silver.fatos import NOMES_TRIBUTO
    chave = codigo or ""
    return NOMES_TRIBUTO.get(chave, chave or "Outro")


def contagens_publicas(db: Session, hoje: date | None = None) -> dict[tuple[str, int], int]:
    """Parcelas públicas por nome do tributo e exercício. Fora da faixa não entra na comparação."""
    hoje = hoje or date.today()
    rows = db.execute(select(Lancamento.tributo, Lancamento.exercicio, func.count()).where(filtro_publico(hoje))
                      .group_by(Lancamento.tributo, Lancamento.exercicio))
    return {(nome_tributo(t), int(ex)): int(n) for t, ex, n in rows}


def avisos_exercicio_incompleto(contagens: dict[tuple[str, int], int], ano: int) -> list[str]:
    """O exercício corrente com menos de 20% das parcelas do anterior ainda não fechou na fonte."""
    por: dict[str, dict[int, int]] = {}
    for (trib, exercicio), n in contagens.items():
        por.setdefault(str(trib), {})[int(exercicio)] = int(n)
    avisos = []
    for trib in sorted(por):
        anterior = por[trib].get(ano - 1, 0)
        if anterior <= 0:
            continue
        if por[trib].get(ano, 0) < 0.20 * anterior:
            avisos.append(f"Exercício {ano} de {trib} incompleto na fonte (Financeiro)")
    return avisos


MINIMO_EMPRESAS_DEBITO = 1000
LIMIAR_DEBITO = 0.99
AVISO_DEBITO = "Indicador de débito da SIL em verificação"


def mensagem_debito(total: int, com_debito: int) -> str | None:
    """99% ou mais com débito, em pelo menos 1.000 empresas: o indicador não entra na tela."""
    if total < MINIMO_EMPRESAS_DEBITO:
        return None
    if com_debito / total >= LIMIAR_DEBITO:
        return AVISO_DEBITO
    return None


def aviso_debito_sil(db: Session) -> str | None:
    """Última leitura da prata. Não altera possui_debito."""
    total, com = db.execute(select(func.count(), func.count().filter(EmpresaSil.possui_debito.is_(True)))
                            .select_from(EmpresaSil)).one()
    return mensagem_debito(int(total or 0), int(com or 0))


def resumo_fora(db: Session, hoje: date | None = None) -> dict[str, tuple[int, float]]:
    """Contagem e soma dos lançamentos fora da faixa. Uma linha pode entrar nos dois."""
    hoje = hoje or date.today()
    out = {}
    for nome, cond in (("exercicio", fora_exercicio(hoje)), ("vencimento", fora_vencimento(hoje))):
        n, valor = db.execute(
            select(func.count(), func.coalesce(func.sum(Lancamento.valor), 0)).where(cond)).one()
        out[nome] = (int(n or 0), float(valor or 0))
    return out

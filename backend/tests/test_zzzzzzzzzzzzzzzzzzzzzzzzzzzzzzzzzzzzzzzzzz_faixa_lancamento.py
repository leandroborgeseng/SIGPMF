"""Exercício e vencimento fora da faixa ficam na prata e saem do cubo, dos KPIs e da ficha.

Só ZZTESTE. O exercício 9000 entra na qualidade; o 2029 do tributo 004 continua público.
"""
from datetime import date

import pytest
from sqlalchemy import delete, select, text

from app.gold.cubos import PASSOS
from app.models.camadas import Lancamento
from app.portal_cidadao.ficha import tributario
from app.silver.faixa_lancamento import SQL_PUBLICO, exercicio_valido, fora_exercicio, fora_vencimento, vencimento_valido

CID = "zzteste-faixa"
HOJE = date(2026, 11, 30)


@pytest.fixture
def limpo(db):
    def zera():
        db.execute(delete(Lancamento).where(Lancamento.chave_origem.like("ZZTESTE-FAIXA-%")))
        db.commit()
    zera()
    yield db
    zera()


def test_limites_da_faixa():
    assert exercicio_valido(1990, HOJE) and exercicio_valido(2029, HOJE) and exercicio_valido(2031, HOJE)
    assert not exercicio_valido(9000, HOJE) and not exercicio_valido(1989, HOJE) and not exercicio_valido(2032, HOJE)
    assert vencimento_valido(None, HOJE) and vencimento_valido(date(2036, 12, 31), HOJE)
    assert not vencimento_valido(date(1800, 1, 1), HOJE) and not vencimento_valido(date(2037, 1, 1), HOJE)


def test_9000_fica_fora_e_2029_do_004_fica(limpo, client, tokens):
    db = limpo
    db.add_all([
        Lancamento(chave_origem="ZZTESTE-FAIXA-9000", exercicio=9000, tributo="001", parcela=1,
                   contribuinte="ZZTESTE", cidadao_id=CID, vencimento=date(2002, 6, 1), valor=10, pago=False),
        Lancamento(chave_origem="ZZTESTE-FAIXA-2029", exercicio=2029, tributo="004", parcela=2,
                   contribuinte="ZZTESTE", cidadao_id=CID, vencimento=date(2029, 3, 1), valor=20, pago=False),
        Lancamento(chave_origem="ZZTESTE-FAIXA-VENC", exercicio=2026, tributo="001", parcela=3,
                   contribuinte="ZZTESTE", cidadao_id=CID, vencimento=date(1800, 1, 1), valor=7, pago=False),
    ])
    db.commit()
    assert db.scalar(select(Lancamento).where(Lancamento.chave_origem == "ZZTESTE-FAIXA-9000")) is not None
    publicos = db.execute(text(
        "SELECT exercicio, tributo FROM silver.lancamentos l "
        f"WHERE {SQL_PUBLICO} AND l.chave_origem LIKE 'ZZTESTE-FAIXA-%'")).all()
    assert (9000, "001") not in publicos and (2026, "001") not in publicos
    assert (2029, "004") in publicos
    sql_cubo = next(sql for nome, sql, _ch in PASSOS if nome == "cubo_tributario")
    assert SQL_PUBLICO in sql_cubo
    chaves = Lancamento.chave_origem.like("ZZTESTE-FAIXA-%")
    ex = db.execute(select(Lancamento.chave_origem, Lancamento.valor).where(fora_exercicio(HOJE), chaves)).all()
    venc = db.execute(select(Lancamento.chave_origem, Lancamento.valor).where(fora_vencimento(HOJE), chaves)).all()
    assert [(c, float(v)) for c, v in ex] == [("ZZTESTE-FAIXA-9000", 10.0)]
    assert [(c, float(v)) for c, v in venc] == [("ZZTESTE-FAIXA-VENC", 7.0)]
    ficha = tributario(db, CID)
    assert [x["exercicio"] for x in ficha["lancamentos"]] == [2029]
    assert ficha["totais"]["lancamentos"] == 1 and ficha["totais"]["parcelas_em_aberto"] == 1
    h = {**tokens["admin_lgpd"], "X-SIGPMF-Motivo": "ZZTESTE auditoria de qualidade"}
    r = client.get("/api/silver/lancamentos-invalidos.csv", headers=h)
    assert r.status_code == 200, r.text
    linhas = r.text.splitlines()
    assert linhas[0] == "contribuinte,exercicio,tributo,parcela"
    assert "ZZTESTE,9000,001,1" in linhas and "ZZTESTE,2026,001,3" in linhas
    assert "ZZTESTE,2029,004,2" not in linhas
    assert client.get("/api/silver/lancamentos-invalidos.csv", headers=tokens["admin"]).status_code == 403
    curto = {**tokens["admin_lgpd"], "X-SIGPMF-Motivo": "curto"}
    assert client.get("/api/silver/lancamentos-invalidos.csv", headers=curto).status_code == 400

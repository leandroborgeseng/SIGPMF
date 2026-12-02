"""A conta pública do portal omite lançamento fora da faixa. Só ZZTESTE.

Vale para GET /portal/me e para a abertura do visualizar-como, os dois via conta_publica.
"""
from datetime import date

from sqlalchemy import delete

from app.models.camadas import Cidadao, Identificador, Lancamento
from app.portal_cidadao.modelos import AcessoCidadao
from app.portal_cidadao.servico import COOKIE, criar_sessao

CID = "zzteste-qa110-me"
CPF = "ZZTESTE-QA110-CPF"
MOTIVO = "ZZTESTE atendimento no balcao"


def _limpa(db):
    db.execute(delete(Lancamento).where(Lancamento.chave_origem.like("ZZTESTE-QA110-ME-%")))
    db.execute(delete(AcessoCidadao).where(AcessoCidadao.cidadao_id == CID))
    db.execute(delete(Identificador).where(Identificador.cidadao_id == CID))
    db.execute(delete(Cidadao).where(Cidadao.cidadao_id == CID))
    db.commit()


def test_me_e_visualizar_como_omitem_exercicio_fora_da_faixa(db, client, tokens):
    _limpa(db)
    db.add(Cidadao(cidadao_id=CID, nome="ZZTESTE QA110", data_nascimento=date(1980, 1, 1), falecido=False))
    db.add(Identificador(cidadao_id=CID, tipo="cpf", valor=CPF))
    db.add_all([
        Lancamento(chave_origem="ZZTESTE-QA110-ME-9000", exercicio=9000, tributo="001", parcela=1,
                   contribuinte="ZZTESTE", cidadao_id=CID, vencimento=date(2002, 6, 1), valor=10, pago=False),
        Lancamento(chave_origem="ZZTESTE-QA110-ME-2025", exercicio=2025, tributo="001", parcela=1,
                   contribuinte="ZZTESTE", cidadao_id=CID, vencimento=date(2025, 3, 1), valor=20, pago=False),
    ])
    token = criar_sessao(db, CID)
    db.commit()
    try:
        me = client.get("/api/portal/me", cookies={COOKIE: token})
        assert me.status_code == 200, me.text
        me_ex = [x["exercicio"] for x in me.json()["lancamentos"]]
        assert 2025 in me_ex and 9000 not in me_ex
        assert me.json()["totais"]["em_aberto"] == 20

        vis = client.post(f"/api/portal/visualizar/{CID}", headers=tokens["admin"],
                          json={"motivo": MOTIVO})
        assert vis.status_code == 200, vis.text
        corpo = vis.json()
        vis_ex = [x["exercicio"] for x in corpo["lancamentos"]]
        assert 2025 in vis_ex and 9000 not in vis_ex
        assert corpo["totais"]["em_aberto"] == 20
        assert corpo["modo_visualizacao"] is True
        assert CPF not in vis.text
        assert "*" in (corpo["cpf"] or "")
    finally:
        _limpa(db)

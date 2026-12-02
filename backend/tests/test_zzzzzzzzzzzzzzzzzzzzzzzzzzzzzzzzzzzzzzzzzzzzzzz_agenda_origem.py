"""Agenda: a espera cabe na janela e uma origem lenta não segura as outras."""
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, update

from app.core.config import get_settings
from app.models.controle import Agendamento, Execucao
from app.services import agenda

AGORA = datetime(2026, 11, 30, 6, 0, tzinfo=UTC)  # 03:00 em America/Sao_Paulo


@pytest.fixture
def janela(monkeypatch):
    monkeypatch.setenv("AGENDA_JANELA", "00:00-06:00")
    monkeypatch.setenv("AGENDA_ESPERA_MAX_H", "20")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_espera_e_o_minimo_entre_o_teto_e_o_fim_da_janela(janela, monkeypatch):
    assert agenda.espera_segundos(AGORA) == 3 * 3600
    monkeypatch.setenv("AGENDA_ESPERA_MAX_H", "1")
    get_settings.cache_clear()
    assert agenda.espera_segundos(AGORA) == 3600


def _estado(db):
    return [(a.id, a.ativo, a.horario, a.ordem, a.ultima_data, a.ultimo_status, a.ultima_execucao_id,
             a.forcar, a.tentativas, a.proxima_tentativa_em) for a in db.scalars(select(Agendamento))]


def _restaura(db, estado):
    for id_, ativo, horario, ordem, ultima, status, ex_id, forcar, tent, prox in estado:
        db.execute(update(Agendamento).where(Agendamento.id == id_).values(
            ativo=ativo, horario=horario, ordem=ordem, ultima_data=ultima, ultimo_status=status,
            ultima_execucao_id=ex_id, forcar=forcar, tentativas=tent, proxima_tentativa_em=prox))
    db.commit()


def _solta(db):
    """A suíte deixa cargas em andamento. Esta prova precisa das três origens livres."""
    ids = list(db.scalars(select(Execucao.id).where(
        Execucao.status == "em_andamento", Execucao.sistema.in_(["DIVIDA", "FINANCEIRO", "SIL"]))))
    if ids:
        db.execute(update(Execucao).where(Execucao.id.in_(ids)).values(status="interrompida"))
        db.commit()
    return ids


def _religa(db, ids):
    if ids:
        db.execute(update(Execucao).where(Execucao.id.in_(ids)).values(status="em_andamento"))
        db.commit()


def _liga(db):
    db.execute(update(Agendamento).values(ativo=False, forcar=False, ultima_data=None, tentativas=0,
                                          proxima_tentativa_em=None, ultimo_status=None, ultima_execucao_id=None))
    for nome, ordem in (("divida", 1), ("financeiro", 2), ("sil", 3)):
        db.execute(update(Agendamento).where(Agendamento.conector == nome).values(
            ativo=True, horario="00:00", ordem=ordem, ultima_data=None))
    db.commit()


def test_divida_demorada_nao_segura_financeiro_nem_sil(db, janela, monkeypatch):
    estado = _estado(db)
    chamadas = []

    def fake(db, ag, agora, leitor=None, esperar=None, parar=None):
        chamadas.append(ag.conector)
        if ag.conector == "divida":
            db.add(Execucao(tipo="carga_completa_conector", sistema="DIVIDA", status="em_andamento", usuario="zzteste-agenda"))
            db.commit()
            return "demorada"
        return "sucesso"

    monkeypatch.setattr(agenda, "executar", fake)
    ocupadas = _solta(db)
    try:
        _liga(db)
        feitos = agenda.ciclo(db, AGORA)
        assert [c for c, _s in feitos] == ["divida", "financeiro", "sil"]
        assert chamadas == ["divida", "financeiro", "sil"]
    finally:
        db.execute(update(Execucao).where(Execucao.usuario == "zzteste-agenda",
                                           Execucao.status == "em_andamento").values(status="interrompida"))
        _religa(db, ocupadas)
        _restaura(db, estado)


def test_duas_cargas_da_mesma_origem_nao_rodam_juntas(db, janela, monkeypatch):
    estado = _estado(db)
    ocupadas = _solta(db)
    db.add(Execucao(tipo="carga_completa_conector", sistema="DIVIDA", status="em_andamento", usuario="zzteste-agenda"))
    db.commit()
    chamadas = []

    def fake(db, ag, agora, leitor=None, esperar=None, parar=None):
        chamadas.append(ag.conector)
        return "sucesso"

    monkeypatch.setattr(agenda, "executar", fake)
    try:
        _liga(db)
        feitos = agenda.ciclo(db, AGORA)
        assert "divida" not in chamadas
        assert [c for c, _s in feitos] == ["financeiro", "sil"]
        assert agenda.chave_origem("divida") == "banco:divida"
        assert agenda.chave_origem("financeiro") == "banco:financeiro"
        assert agenda.chave_origem("sil") == "api:sil"
    finally:
        db.execute(update(Execucao).where(Execucao.usuario == "zzteste-agenda",
                                           Execucao.status == "em_andamento").values(status="interrompida"))
        _religa(db, ocupadas)
        _restaura(db, estado)

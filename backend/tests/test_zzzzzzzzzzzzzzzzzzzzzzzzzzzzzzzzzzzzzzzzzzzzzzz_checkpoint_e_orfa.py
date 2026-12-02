"""Checkpoint da conta corrente na incremental, e execução órfã do CSV físico da SIL."""
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select

from app.connectors.sqlserver.politicas import ORDEM_KEYSET_CC
from app.core import recursos
from app.core.config import get_settings
from app.models.camadas import RegistroBronze
from app.models.controle import Agendamento, Auditoria, CheckpointCarga, Execucao, Log
from app.services import carga_completa as ccomp
from app.services import carga_sil_imoveis as sil
from app.services import trava as tv

TABELA = "Divida_Conta_Corrente"


class _Leitor:
    def __init__(self, linhas, falhar_na):
        self.linhas = linhas
        self.falhar_na = falhar_na
        self.cc = 0
        self.cursores = []
        self.lidos = []
        self._divida = 0

    def abrir(self):
        return self

    def close(self):
        return None

    def ler_pagina(self, conn, tabela, pol, ordem, ultima, limite, desde=None, alinhada=False, ate=None):
        if tabela != TABELA:
            self._divida += 1
            if self._divida == 1:
                return [{"CODI": "ZZTESTE-CC-DIV", "SEQU": "00", "ANO": 2024, "Nr_Carne": 1, "Cod_Nat": 1,
                         "DT_INSCR": datetime(2024, 3, 1), "DT_VENC": datetime(2024, 12, 20), "VR_ORIGEM": 1.0,
                         "VR_TOTA_DIVI": 1.0, "VR_PAGO_TOTAL": 0.0, "STATUS": "A", "SITUACAO": 1,
                         "DT_PAGAMENTO": None, "Data_Extincao": None, "QTDE_PROTESTO": 0, "NR_PROC": None,
                         "DT_CALCULO": datetime(2026, 11, 28), "COMPO": "D"}]
            return []
        self.cc += 1
        self.cursores.append(ultima)
        if self.falhar_na is not None and self.cc == self.falhar_na:
            raise RuntimeError("zzteste falha ao abrir o lote seguinte")
        depois = [r for r in self.linhas if ultima is None or _chave(r) > ultima]
        pagina = depois[:limite]
        self.lidos.extend(r["Sequencia"] for r in pagina)
        return pagina


def _chave(row):
    return (row["Data_Movimentacao"], row["Sequencia"], row["CODI"], row["SEQU"], row["ANO"])


def _linhas():
    base = datetime(2026, 11, 28, 10, 0)
    return [{"Data_Movimentacao": base.replace(minute=i), "Sequencia": i, "CODI": f"ZZTESTE-CC-{i}",
             "SEQU": "00", "ANO": 2020, "Vr_Pago": 1.0, "Compo": "D"} for i in range(1, 7)]


def test_falha_no_lote_3_e_retomada_comeca_no_lote_4(db, monkeypatch):
    monkeypatch.setenv("CARGA_COMPLETA_LOTE", "1")
    monkeypatch.setenv("CARGA_COMPLETA_PAUSA_MS", "0")
    monkeypatch.setattr(recursos, "disco", lambda: recursos.Uso(total=100, livre=50))
    monkeypatch.setattr(ccomp, "_camadas", lambda *a, **k: None)
    get_settings.cache_clear()
    db.execute(delete(CheckpointCarga).where(CheckpointCarga.sistema == "DIVIDA", CheckpointCarga.tabela == TABELA))
    db.execute(delete(RegistroBronze).where(RegistroBronze.sistema_origem == "DIVIDA",
                                            RegistroBronze.id_origem.like("ZZTESTE-CC-%")))
    db.commit()
    linhas = _linhas()
    ex = Execucao(tipo="carga_completa_conector", sistema="DIVIDA", status="em_andamento", modo="incremental",
                  usuario="zzteste-cc")
    db.add(ex)
    db.commit()
    leitor = _Leitor(linhas, falhar_na=4)
    try:
        with pytest.raises(RuntimeError):
            ccomp._executa_incremental(db, ex, "divida", "DIVIDA", leitor)
    except Exception:
        db.rollback()
        raise
    db.rollback()
    cp = db.scalar(select(CheckpointCarga).where(CheckpointCarga.sistema == "DIVIDA", CheckpointCarga.tabela == TABELA))
    assert cp is not None and cp.concluida is False
    assert cp.ultima_chave["v"] == 2
    assert cp.ultima_chave["ordem"] == list(ORDEM_KEYSET_CC)
    assert leitor.lidos == [1, 2, 3]
    leitor2 = _Leitor(linhas, falhar_na=None)
    ccomp._executa_incremental(db, ex, "divida", "DIVIDA", leitor2)
    assert leitor2.cursores[0] == _chave(linhas[2])
    assert leitor2.lidos[0] == 4
    db.execute(delete(CheckpointCarga).where(CheckpointCarga.sistema == "DIVIDA", CheckpointCarga.tabela == TABELA))
    db.execute(delete(RegistroBronze).where(RegistroBronze.sistema_origem == "DIVIDA",
                                            RegistroBronze.id_origem.like("ZZTESTE-CC-%")))
    db.commit()
    get_settings.cache_clear()


def test_sil_imoveis_orfa_interrompe_e_a_agenda_acompanha(db):
    velha = Execucao(tipo=sil.TIPO, sistema="SIL", status="em_andamento", usuario="zzteste-sil",
                     atualizado_em=datetime.now(UTC) - timedelta(hours=2))
    recente = Execucao(tipo=sil.TIPO, sistema="SIL", status="em_andamento", usuario="zzteste-sil",
                       atualizado_em=datetime.now(UTC))
    db.add_all([velha, recente])
    db.commit()
    ag = db.scalar(select(Agendamento).where(Agendamento.conector == "sil"))
    guardado = (ag.ultimo_status, ag.ultima_execucao_id, ag.ultima_mensagem, ag.ultimo_fim_em)
    ag.ultimo_status = "em_andamento"
    ag.ultima_execucao_id = velha.id
    db.commit()
    try:
        assert sil.interromper_orfas(db) == 1
        db.refresh(velha)
        db.refresh(recente)
        db.refresh(ag)
        assert velha.status == "interrompida"
        assert recente.status == "em_andamento"
        assert ag.ultimo_status == "interrompida"
        assert db.scalar(select(Log).where(Log.execucao_id == velha.id, Log.nivel == "WARN")) is not None
        assert db.scalar(select(Auditoria).where(Auditoria.acao == "execucao_interrompida",
                                                 Auditoria.alvo == f"execucao:{velha.id}")) is not None
    finally:
        ag.ultimo_status, ag.ultima_execucao_id, ag.ultima_mensagem, ag.ultimo_fim_em = guardado
        recente.status = "cancelada"
        db.commit()


def test_cemiterio_interrompido_nao_fica_em_andamento_na_agenda(db):
    ex = Execucao(tipo="carga_completa_conector", sistema="CEMITERIO", status="em_andamento", etapa="prata",
                  usuario="zzteste-cem")
    db.add(ex)
    db.commit()
    ag = db.scalar(select(Agendamento).where(Agendamento.conector == "cemiterio"))
    guardado = (ag.ultimo_status, ag.ultima_execucao_id, ag.ultima_mensagem, ag.ultimo_fim_em)
    ag.ultimo_status = "em_andamento"
    ag.ultima_execucao_id = ex.id
    db.commit()
    try:
        tv.interromper(db, ex, "sistema", "reinício do servidor", automatico=True)
        db.commit()
        db.refresh(ex)
        db.refresh(ag)
        assert ex.status == "interrompida"
        assert ag.ultimo_status == "interrompida"
    finally:
        ag.ultimo_status, ag.ultima_execucao_id, ag.ultima_mensagem, ag.ultimo_fim_em = guardado
        db.commit()

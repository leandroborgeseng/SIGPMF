"""HTTP 500 da SIL depois das retentativas: fim de lista só além do último CCM.

Lote incompleto ou checkpoint já no fim conclui. Lote cheio continua falha. MockTransport, ZZTESTE.
"""
import logging

import httpx
import pytest
from sqlalchemy import delete, select

from app.bronze.ingestao import ambiente_da_origem
from app.connectors.sil.conector import ConfigSil, SilConnector
from app.core import recursos
from app.core.config import get_settings
from app.models.camadas import RegistroBronze
from app.models.controle import CheckpointCarga, Execucao
from app.services import carga_completa as ccomp

HOST = "sandbox.zzfim.invalid"
TOKEN = "ZZTOKEN-FIM"
MSG = "SIL: fim por 500 após o último CCM"


def _cfg():
    return ConfigSil(base_url=f"https://{HOST}/v1", client_id="zz-id", client_secret="zz-segredo-sintetico-fim",
                     tentativas=0, backoff_s=0, backoff_max_s=0, req_por_s=1000, timeout_s=1, max_lotes_por_execucao=5)


class Api:
    def __init__(self, respostas):
        self.respostas, self.sequencias = list(respostas), []

    def __call__(self, req):
        if req.url.path.endswith("/api/authenticate"):
            return httpx.Response(200, json={"access_token": TOKEN, "expires_in": 600})
        self.sequencias.append(int(req.url.params["Sequencia"]))
        r = self.respostas.pop(0) if self.respostas else (404, {"e": "zz"})
        return httpx.Response(r[0], json=r[1])


def _con(api):
    return SilConnector(_cfg(), transporte=httpx.MockTransport(api), esperar=lambda s: None, amostra_limite=1000,
                        max_lotes=5)


def _lote(ccms):
    return (200, {"empresas": [{"empresa": {"Ccm": str(c), "Nome": f"EMPRESA ZZTESTE {c}"}} for c in ccms]})


@pytest.fixture()
def ambiente(db, monkeypatch):
    monkeypatch.setenv("CARGA_COMPLETA_LOTE", "1000")
    monkeypatch.setenv("CARGA_COMPLETA_PAUSA_MS", "0")
    monkeypatch.setattr(recursos, "disco", lambda: recursos.Uso(total=100, livre=50))
    get_settings.cache_clear()
    db.execute(delete(RegistroBronze).where(RegistroBronze.sistema_origem == "SIL"))
    db.execute(delete(CheckpointCarga).where(CheckpointCarga.sistema == "SIL"))
    db.commit()
    yield monkeypatch
    get_settings.cache_clear()


def _rodar(db, api):
    ex = Execucao(tipo="carga_completa", sistema="SIL", status="em_andamento", usuario="admin@aion.local")
    db.add(ex)
    db.commit()
    ccomp.rodar(ex.id, "sil", None, leitor=_con(api), db=db)
    db.expire_all()
    return db.get(Execucao, ex.id)


def _cp(db):
    return db.scalar(select(CheckpointCarga).where(CheckpointCarga.sistema == "SIL", CheckpointCarga.tabela == "Empresas"))


def test_lote_incompleto_e_500_conclui(db, ambiente, caplog):
    api = Api([_lote(range(1, 34)), (500, {})])
    with caplog.at_level(logging.WARNING, logger="sigpmf.sil"):
        ex = _rodar(db, api)
    assert ex.status == "sucesso", ex.mensagem
    assert _cp(db).concluida is True
    assert api.sequencias == [1, 34]
    fim = [r.getMessage() for r in caplog.records if r.getMessage().startswith("SIL: fim por 500")]
    assert fim == [MSG]


def test_lote_cheio_e_500_continua_falha(db, ambiente, caplog):
    api = Api([_lote(range(1, 51)), (500, {})])
    with caplog.at_level(logging.WARNING, logger="sigpmf.sil"):
        ex = _rodar(db, api)
    assert ex.status == "falha"
    cp = _cp(db)
    assert cp is None or cp.concluida is False
    assert not any(r.getMessage().startswith("SIL: fim por 500") for r in caplog.records)


def test_retomada_no_checkpoint_500_conclui_e_a_proxima_recomeça(db, ambiente, caplog):
    db.add(CheckpointCarga(sistema="SIL", tabela="Empresas", ambiente=ambiente_da_origem("SIL"),
                           ultima_chave=[101750], concluida=False, posicao=1))
    db.commit()
    api = Api([(500, {})])
    with caplog.at_level(logging.WARNING, logger="sigpmf.sil"):
        ex = _rodar(db, api)
    assert ex.status == "sucesso", ex.mensagem
    assert _cp(db).concluida is True
    assert api.sequencias == [101751]
    fim = [r.getMessage() for r in caplog.records if r.getMessage().startswith("SIL: fim por 500")]
    assert fim == [MSG]
    assert "101750" not in MSG and "101751" not in MSG
    api2 = Api([_lote([1]), (404, {"e": "zz"})])
    ex2 = _rodar(db, api2)
    assert ex2.status == "sucesso", ex2.mensagem
    assert api2.sequencias[0] == 1

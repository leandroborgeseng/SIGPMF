"""Eddydata: só GET, sem rede real. Token, chave e valores de registro não aparecem no log."""
import base64
import json
import logging
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import bcrypt
import httpx
import pytest
from sqlalchemy import func, select

from app.connectors.eddydata.cliente import (
    ClienteEddydata,
    ErroConfiguracao,
    ErroEddydata,
    FalhaCredencial,
    OperacaoProibida,
    checa_operacao,
    checa_query,
)
from app.connectors.eddydata.conector import _FILHOS, EddydataConnector
from app.connectors.eddydata.config import ConfigEddydata
from app.connectors.eddydata.prata import (
    avisos_esquema,
    empenho_liquido,
    estado_pagina,
    exercicios_no_intervalo,
    id_do_ano,
    mascara_cpf,
    projeta,
    reserva_liquida,
    vincula_reserva,
)
from app.connectors.eddydata.recursos import (
    COLUNAS_BRONZE,
    ESCOPO_OBRIGATORIO,
    IGNORADOS,
    MOTIVO_SALDOS_ESTOQUE,
    RECURSOS_PERMITIDOS,
    RELATIONS,
    SEM_ESCOPO,
)
from app.models.camadas import Cidadao, RegistroBronze
from app.models.controle import Agendamento, Execucao, Log
from app.models.eddydata import (
    EddyContrato,
    EddyEmpenho,
    EddyFavorecido,
    EddyFicha,
    EddyReserva,
    EddyReservaEstorno,
    EddyReservaItem,
    EddyUnidade,
)
from app.services.painel_eddydata import painel
from app.silver.eddydata import projetar

BACKEND = Path(__file__).resolve().parents[1]
CPF = "00000000000"


def _jwt(payload: dict) -> str:
    def pedaco(b: bytes) -> str:
        return base64.urlsafe_b64encode(b).decode().rstrip("=")
    return pedaco(b'{"alg":"none"}') + "." + pedaco(json.dumps(payload).encode()) + "." + pedaco(b"{}")


def _chave() -> str:
    return bcrypt.hashpw(b"semente-de-teste", bcrypt.gensalt(rounds=4)).decode()


def _liga(monkeypatch, token: str, **extra):
    monkeypatch.setenv("EDDYDATA_BASE_URL", "https://eddy.example")
    monkeypatch.setenv("EDDYDATA_SUBDOMINIO", "cidade")
    monkeypatch.setenv("EDDYDATA_TOKEN", token)
    monkeypatch.setenv("EDDYDATA_CIDADE", "1")
    for k, v in extra.items():
        monkeypatch.setenv(k, v)


def _cfg(monkeypatch, token: str, **extra) -> ConfigEddydata:
    _liga(monkeypatch, token, **extra)
    return ConfigEddydata.do_ambiente()


def _pagina(content, first=True, last=True):
    return {"content": content, "first": first, "last": last, "numberOfElements": len(content)}


class _Relogio:
    def __init__(self):
        self.t = 0.0
        self.dormiu: list[float] = []

    def agora(self) -> float:
        return self.t

    def dormir(self, s: float) -> None:
        self.dormiu.append(s)
        self.t += s


def test_conector_somente_leitura():
    """Allowlist GET antes da rede. Segmento proibido não abre conexão."""
    proibidos = (
        "integrar", "envio-integracao", "login", "token", "importar", "gerar", "remover",
        "storages", "download", "anexos", "usuario", "usuario-perfil", "importar-dados",
    )
    for nome in proibidos:
        caminho = f"/api/v1/cidade/1/{nome}/0/10"
        with pytest.raises(OperacaoProibida):
            checa_operacao("GET", caminho, subdominio="cidade", cidade="1")
    with pytest.raises(OperacaoProibida):
        checa_operacao("POST", "/api/v1/cidade/1/unidades/0/10", subdominio="cidade", cidade="1")
    with pytest.raises(OperacaoProibida):
        checa_operacao("PUT", "/api/v1/cidade/1/unidades/0/10", subdominio="cidade", cidade="1")
    with pytest.raises(OperacaoProibida):
        checa_query({"cpf": "1"})
    with pytest.raises(OperacaoProibida):
        checa_query({"nome": "x"})
    assert checa_operacao("GET", "/api/v1/cidade/1/unidades/0/10", subdominio="cidade", cidade="1").endswith("/unidades/0/10")

    def estourou(_request):
        raise AssertionError("rede")

    cfg = ConfigEddydata(
        base_url="https://eddy.example", subdominio="cidade", token="t", base_url_homolog=None,
        subdominio_homolog=None, usar_homolog=False, cidade="1", timeout_s=5, tentativas=0,
        req_por_s=20, limite_pagina=200, assinatura="nenhuma", exercicios_atras=1, carregar_almox=False,
    )
    cliente = ClienteEddydata(cfg, transport=httpx.MockTransport(estourou), relogio_epoch=lambda: 1_700_000_000)
    with pytest.raises(OperacaoProibida):
        cliente.get("/api/v1/cidade/1/integrar/0/10")
    with pytest.raises(OperacaoProibida):
        cliente.get("/api/v1/cidade/1/unidades/0/10", {"cpf": "abc"})
    cliente.fechar()
    texto = (BACKEND / "app/connectors/eddydata/cliente.py").read_text(encoding="utf-8")
    assert "verify=False" not in texto and "verify = False" not in texto


def test_tls_usa_o_pem_compartilhado():
    import ssl

    from app.connectors._certs import PEM, contexto_tls
    ctx = contexto_tls()
    assert isinstance(ctx, ssl.SSLContext) and Path(PEM).is_file()
    assert "certum_dv_tls_g2_r39.pem" in (BACKEND / "app/connectors/portal_rh/servidores.py").read_text(encoding="utf-8")


def test_duas_bases_sem_fallback(monkeypatch):
    monkeypatch.delenv("EDDYDATA_BASE_URL", raising=False)
    monkeypatch.delenv("EDDYDATA_SUBDOMINIO", raising=False)
    monkeypatch.delenv("EDDYDATA_TOKEN", raising=False)
    monkeypatch.delenv("EDDYDATA_USAR_HOMOLOG", raising=False)
    assert ConfigEddydata.do_ambiente().habilitado is False
    _liga(monkeypatch, "tok")
    monkeypatch.setenv("EDDYDATA_USAR_HOMOLOG", "true")
    cfg = ConfigEddydata.do_ambiente()
    assert cfg.habilitado is False and cfg.par_ativo() is None
    monkeypatch.setenv("EDDYDATA_BASE_URL_HOMOLOG", "http://homo.example:3000")
    monkeypatch.setenv("EDDYDATA_SUBDOMINIO_HOMOLOG", "cidade_homo")
    cfg = ConfigEddydata.do_ambiente()
    par = cfg.par_ativo()
    assert par is not None and par[0] == "homologacao" and par[1] == "http://homo.example:3000"
    assert "eddy.example" not in par[1]
    assert "tok" not in repr(cfg)


def test_desligado_nao_conecta(monkeypatch):
    monkeypatch.delenv("EDDYDATA_BASE_URL", raising=False)
    monkeypatch.delenv("EDDYDATA_SUBDOMINIO", raising=False)
    monkeypatch.delenv("EDDYDATA_TOKEN", raising=False)

    def estourou(_request):
        raise AssertionError("rede")

    r = EddydataConnector(transporte=httpx.MockTransport(estourou)).testar_conexao()
    assert r["ok"] is False and "EDDYDATA_BASE_URL" in r["erro"]


def test_assinatura_infinity_e_formula(monkeypatch):
    chave = _chave()
    token = _jwt({"id": 0, "iat": 1_000, "chave": chave, "sistema": "SWAGGER"})
    visto = {}

    def handler(request: httpx.Request):
        visto["codigo"] = request.headers.get("codigo")
        visto["auth"] = request.headers.get("authorization")
        visto["agora"] = request.headers.get("agora")
        return httpx.Response(200, json=_pagina([]))

    cfg = _cfg(monkeypatch, token)
    rel = _Relogio()
    cliente = ClienteEddydata(cfg, transport=httpx.MockTransport(handler), relogio=rel.agora, dormir=rel.dormir,
                              relogio_epoch=lambda: 1_700_000_000)
    cliente.get(cliente.caminho_lista("unidades", 0, 10), {"ppa.id": "7"})
    assert visto["auth"] == f"JWT {token}"
    assert bcrypt.checkpw(b"Infinity", visto["codigo"].encode())
    assert visto["agora"] == "1700000000"
    cliente.fechar()

    token2 = _jwt({"id": 4, "iat": 1_000, "chave": chave})
    cfg2 = _cfg(monkeypatch, token2, EDDYDATA_ASSINATURA="auto")

    def handler2(request: httpx.Request):
        visto["codigo2"] = request.headers.get("codigo")
        return httpx.Response(200, json=_pagina([]))

    cliente2 = ClienteEddydata(cfg2, transport=httpx.MockTransport(handler2), relogio=rel.agora, dormir=rel.dormir,
                               relogio_epoch=lambda: 1_008)
    cliente2.get(cliente2.caminho_lista("unidades", 0, 10))
    assert bcrypt.checkpw(b"2", visto["codigo2"].encode())
    cliente2.fechar()


def test_401_troca_uma_vez_e_depois_falha(monkeypatch):
    chave = _chave()
    token = _jwt({"id": 0, "iat": 1, "chave": chave})
    respostas = [401, 200]

    def handler(request: httpx.Request):
        status = respostas.pop(0)
        if status == 200:
            assert "codigo" not in request.headers
        return httpx.Response(status, json=_pagina([{"id": 1}]) if status == 200 else {"message": "Unauthorized"})

    cfg = _cfg(monkeypatch, token, EDDYDATA_TENTATIVAS="0", EDDYDATA_REQ_POR_S="20")
    rel = _Relogio()
    cliente = ClienteEddydata(cfg, transport=httpx.MockTransport(handler), relogio=rel.agora, dormir=rel.dormir,
                              relogio_epoch=lambda: 10)
    assert cliente.get(cliente.caminho_lista("unidades", 0, 10))["content"][0]["id"] == 1
    assert cliente.chamadas == 2
    cliente.fechar()

    respostas2 = [401, 401]

    def handler_falha(_request):
        return httpx.Response(respostas2.pop(0), text="Unauthorized")

    cliente2 = ClienteEddydata(cfg, transport=httpx.MockTransport(handler_falha), relogio=rel.agora, dormir=rel.dormir,
                               relogio_epoch=lambda: 10)
    with pytest.raises(FalhaCredencial):
        cliente2.get(cliente2.caminho_lista("unidades", 0, 10))
    assert respostas2 == []
    cliente2.fechar()


def test_exp_vencido_nao_conecta(monkeypatch):
    token = _jwt({"id": 0, "iat": 1, "exp": 10, "chave": _chave()})

    def estourou(_request):
        raise AssertionError("rede")

    cfg = _cfg(monkeypatch, token)
    cliente = ClienteEddydata(cfg, transport=httpx.MockTransport(estourou), relogio_epoch=lambda: 11)
    with pytest.raises(FalhaCredencial, match="vencido"):
        cliente.get(cliente.caminho_lista("unidades", 0, 10))
    cliente.fechar()


def test_500_de_configuracao_nao_repete(monkeypatch):
    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})
    n = {"c": 0}

    def handler(_request):
        n["c"] += 1
        return httpx.Response(500, json={"message": "Condições obrigatórias não satisfeitas para essa chamada (ppa.id)"})

    cfg = _cfg(monkeypatch, token, EDDYDATA_TENTATIVAS="3")
    rel = _Relogio()
    cliente = ClienteEddydata(cfg, transport=httpx.MockTransport(handler), relogio=rel.agora, dormir=rel.dormir,
                              relogio_epoch=lambda: 10)
    with pytest.raises(ErroConfiguracao, match="ppa.id") as exc:
        cliente.get(cliente.caminho_lista("unidades", 0, 10))
    assert n["c"] == 1 and exc.value.filtros == "ppa.id" and rel.dormiu == []
    cliente.fechar()


def test_429_espera_e_repete(monkeypatch):
    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})
    fila = [429, 200]

    def handler(_request):
        status = fila.pop(0)
        headers = {"Retry-After": "7"} if status == 429 else {}
        return httpx.Response(status, headers=headers, json=_pagina([]))

    cfg = _cfg(monkeypatch, token, EDDYDATA_TENTATIVAS="2", EDDYDATA_REQ_POR_S="20")
    rel = _Relogio()
    cliente = ClienteEddydata(cfg, transport=httpx.MockTransport(handler), relogio=rel.agora, dormir=rel.dormir,
                              relogio_epoch=lambda: 10)
    assert cliente.get(cliente.caminho_lista("unidades", 0, 10))["last"] is True
    assert 7 in rel.dormiu
    cliente.fechar()


def test_log_nao_tem_segredo(monkeypatch, caplog):
    chave = _chave()
    token = _jwt({"id": 0, "iat": 1, "chave": chave})
    caplog.set_level(logging.INFO, logger="sigpmf.conector.eddydata")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    def handler(request: httpx.Request):
        codigo = request.headers.get("codigo") or ""
        return httpx.Response(200, json=_pagina([{"id": 3, "cpf": CPF}]), headers={"x-codigo": codigo})

    cfg = _cfg(monkeypatch, token, EDDYDATA_REQ_POR_S="20")
    rel = _Relogio()
    cliente = ClienteEddydata(cfg, transport=httpx.MockTransport(handler), relogio=rel.agora, dormir=rel.dormir,
                              relogio_epoch=lambda: 50)
    cliente.get(cliente.caminho_lista("empenhos", 0, 10), {"dataEmpenho$ge": "2026-01-01", "relations": "orgao"})
    texto = caplog.text
    assert token not in texto and chave not in texto and CPF not in texto
    assert "2026-01-01" not in texto and "Infinity" not in texto
    assert "codigo" not in texto.lower() or "Authorization" not in texto
    assert "/api/v1/{subdominio}/{cidade}/empenhos/{pagina}/{limite}" in texto
    cliente.fechar()


def _conector(monkeypatch, token, handler, hoje=date(2026, 11, 30)):
    cfg = _cfg(monkeypatch, token, EDDYDATA_REQ_POR_S="20", EDDYDATA_TENTATIVAS="0")
    rel = _Relogio()
    return EddydataConnector(cfg, transporte=httpx.MockTransport(handler), esperar=rel.dormir, relogio=rel.agora,
                             relogio_epoch=lambda: 50, hoje=hoje)


def test_envelope_detecta_pagina_1_e_lista_pura(monkeypatch):
    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})
    modo = {"puro": False}

    def handler(request: httpx.Request):
        path = request.url.path
        if modo["puro"]:
            if "planos-plurianuais" in path:
                return httpx.Response(200, json=[{"id": 7, "orgaos": [{"id": 4}]}])
            if "contratos" in path:
                return httpx.Response(200, json=[{"id": 4, "numero": "A", "valor_contrato": "1", "fornecedor_id": 8}])
            return httpx.Response(200, json=[])
        if "planos-plurianuais" in path:
            return httpx.Response(200, json=_pagina([{"id": 7, "orgaos": [{"id": 4}]}]))
        if "ppa-periodos" in path or "reservas-dotacao" in path:
            return httpx.Response(200, json=_pagina([]))
        if "contratos" in path:
            return httpx.Response(200, json=_pagina(
                [{"id": 9, "numero": "B", "valor_contrato": "2", "fornecedor_id": 3}], first=True, last=True))
        return httpx.Response(200, json=_pagina([]))

    con = _conector(monkeypatch, token, handler)
    s = con.abrir()
    try:
        linhas = con.ler_pagina(s, "contratos", None, ("id",), None, 50)
    finally:
        s.close()
    assert [x["id"] for x in linhas] == ["9"]

    modo["puro"] = True
    con2 = _conector(monkeypatch, token, handler)
    s2 = con2.abrir()
    try:
        linhas = con2.ler_pagina(s2, "contratos", None, ("id",), None, 50)
    finally:
        s2.close()
    assert [x["id"] for x in linhas] == ["4"]


def test_escopo_nao_chuta_id_um(monkeypatch):
    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})
    chamadas = []

    def handler(request: httpx.Request):
        chamadas.append((request.url.path, dict(request.url.params)))
        if "planos-plurianuais" in request.url.path:
            item = {"id": 7, "anoInicial": 2025, "anoFinal": 2026,
                    "exercicios": [{"id": 15, "ano": 2026}, {"id": 14, "ano": 2025}, {"id": 9, "ano": 2020}],
                    "orgaos": [{"id": 4}, {"id": 8}]}
            return httpx.Response(200, json=_pagina([item]))
        return httpx.Response(200, json=_pagina([]))

    con = _conector(monkeypatch, token, handler)
    s = con.abrir()
    try:
        con.ler_pagina(s, "empenhos", None, ("id",), None, 20)
    finally:
        s.close()
    pares = [p for path, p in chamadas if "/empenhos/" in path]
    assert pares
    assert {p["orgao.id"] for p in pares} == {"4", "8"}
    assert {p["exercicio.id"] for p in pares} == {"14", "15"}
    assert all(p.get("orgao.id") != "1" and p.get("exercicio.id") != "1" for p in pares)

    def vazio(request: httpx.Request):
        chamadas.append((request.url.path, {}))
        return httpx.Response(200, json=_pagina([]))

    chamadas.clear()
    con2 = _conector(monkeypatch, token, vazio)
    s2 = con2.abrir()
    try:
        with pytest.raises(ErroConfiguracao, match="orgao.id"):
            con2.ler_pagina(s2, "empenhos", None, ("id",), None, 20)
    finally:
        s2.close()
    assert not any("/empenhos/" in p for p, _ in chamadas)


def test_incremental_nao_vai_para_o_log(monkeypatch, caplog):
    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})
    caplog.set_level(logging.INFO, logger="sigpmf.conector.eddydata")
    visto = {}

    def handler(request: httpx.Request):
        if "planos-plurianuais" in request.url.path:
            return httpx.Response(200, json=_pagina([{"id": 7, "orgaos": [{"id": 4}]}]))
        if "ppa-periodos" in request.url.path or "reservas-dotacao" in request.url.path:
            return httpx.Response(200, json=_pagina([]))
        visto["q"] = dict(request.url.params)
        return httpx.Response(200, json=_pagina([{"id": 3, "numero": "1", "valor_contrato": "9", "fornecedor_id": 8}]))

    con = _conector(monkeypatch, token, handler)
    s = con.abrir()
    try:
        con.ler_pagina(s, "contratos", None, ("id",), None, 10, desde=("data_inicio", "2026-01-01"))
    finally:
        s.close()
    assert visto["q"]["data_inicio$ge"] == "2026-01-01"
    assert visto["q"]["orgao.id"] == "4"
    assert "fornecedor" not in visto["q"].get("relations", "")
    assert "2026-01-01" not in caplog.text


def test_projecao_mascara_e_nao_guarda_pii():
    unidade = projeta("unidades", {"id": 1, "nome": "Gabinete", "codigo": "01", "tipo": "O", "ativo": True,
                                   "cpf": CPF, "telefone": "1633330000", "email": "a@b.c", "responsavel": "Fulano"})
    assert set(unidade) == {"id", "codigo", "nome", "tipo", "ativo"}
    assert CPF not in json.dumps(unidade)
    fav = projeta("favorecidos", {"id": 2, "nome": "Ana", "cpf": CPF})
    assert fav["tipo"] == "PF" and fav["documento"] == mascara_cpf(CPF) == "***.000.000-**"
    assert CPF not in json.dumps(fav)
    assert avisos_esquema("unidades", {"nome": "U", "colunas": [{"nome": "id"}]}) == ["nome"]
    assert avisos_esquema("unidades", {"nome": "U", "colunas": [{"nome": "id"}, {"nome": "nome"}]}) == []
    assert avisos_esquema("unidades", ["id"]) == ["formato"]


def test_prata_mascara_cpf_e_nao_cria_cidadao(db):
    antes = db.scalar(select(func.count()).select_from(Cidadao))
    ex = Execucao(tipo="amostra_conector", sistema="EDDYDATA", status="sucesso")
    db.add(ex)
    db.flush()
    db.add(RegistroBronze(
        sistema_origem="EDDYDATA", tabela="favorecidos", id_origem="9", ambiente_origem="cidade",
        dados={"id": "9", "nome": "Ana", "documento": CPF, "tipo": "PF"}, hash="e" * 64, execucao_id=ex.id,
    ))
    db.add(RegistroBronze(
        sistema_origem="EDDYDATA", tabela="unidades", id_origem="3", ambiente_origem="cidade",
        dados={"id": "3", "codigo": "01", "nome": "Gabinete", "tipo": "O", "ativo": True},
        hash="u" * 64, execucao_id=ex.id,
    ))
    db.flush()
    assert projetar(db)["linhas"] == 2
    fav = db.scalar(select(EddyFavorecido).where(EddyFavorecido.id_origem == "9"))
    assert fav.documento == "***.000.000-**" and fav.tipo == "PF"
    assert db.scalar(select(func.count()).select_from(Cidadao)) == antes
    uni = db.scalar(select(EddyUnidade).where(EddyUnidade.id_origem == "3"))
    assert uni.nome == "Gabinete" and uni.codigo == "01"


def test_painel_periodo_e_prazo(db):
    db.add(EddyUnidade(id_origem="3", ambiente="cidade", nome="Saude", codigo="01"))
    db.add(EddyFicha(id_origem="1", ambiente="cidade", valor=100, ano=2026, unidade_id="3"))
    db.add(EddyEmpenho(id_origem="1", ambiente="cidade", valor=80, data=date(2026, 6, 1), unidade_id="3"))
    db.add(EddyEmpenho(id_origem="2", ambiente="cidade", valor=50, data=date(2025, 6, 1), unidade_id="3"))
    db.add(EddyFavorecido(id_origem="9", ambiente="cidade", nome="Ana", documento="***.000.000-**", tipo="PF"))
    db.add(EddyContrato(id_origem="1", ambiente="cidade", numero="12", objeto="Merenda", valor=10,
                        vigencia_fim=date(2026, 12, 15), favorecido_id="9"))
    db.flush()
    corpo = painel(db, hoje=date(2026, 11, 30))
    linha = corpo["por_secretaria"][0]
    assert linha["secretaria"] == "Saude" and linha["empenhado"] == "80.00" and linha["anterior"]["empenhado"] == "50.00"
    assert corpo["contratos"][0]["faixa"] == "30" and corpo["contratos"][0]["favorecido"] == "pessoa física"
    assert "Ana" not in json.dumps(corpo["contratos"])


def test_agenda_desligada_e_revisao_0056(db):
    ag = db.scalar(select(Agendamento).where(Agendamento.conector == "eddydata"))
    assert ag is not None and ag.horario == "06:10" and ag.ativo is False and ag.ordem == 12
    from alembic.script import ScriptDirectory

    from tests.conftest import alembic_cfg
    script = ScriptDirectory.from_config(alembic_cfg())
    assert script.get_heads() == ["0058"]
    rev = script.get_revision("0056")
    assert rev.down_revision == "0055"
    assert script.get_revision("0058").down_revision == "0057"
    assert script.get_revision("0057").down_revision == "0056"
    assert script.get_revision("0055").down_revision == "0054"
    for nome in ("0055_eddydata.py", "0056_eddydata_ajuste.py"):
        texto = (BACKEND / "alembic/versions" / nome).read_text(encoding="utf-8").lower()
        assert " drop " not in texto and "delete " not in texto and "truncate" not in texto


def test_cnpj_so_digitos_e_recusa_like(monkeypatch, caplog):
    with pytest.raises(OperacaoProibida):
        checa_query({"nome$ilike": "ZZTESTE"})
    with pytest.raises(OperacaoProibida):
        checa_query({"nome$like": "%ZZ%"})
    with pytest.raises(OperacaoProibida):
        checa_query({"cpf_cnpj": "00000000000"})
    with pytest.raises(OperacaoProibida):
        checa_query({"cpf": "00000000000191"})
    with pytest.raises(OperacaoProibida):
        checa_query({"nome": "ZZTESTE"})
    assert checa_query({"cpf_cnpj": "00.000.000/0001-91"}) == {"cpf_cnpj": "00000000000191"}
    assert checa_query({"id$in": "1,2", "fornecedor_id": "8"}) == {"id$in": "1,2", "fornecedor_id": "8"}

    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})
    caplog.set_level(logging.INFO, logger="sigpmf.conector.eddydata")
    visto = {}

    def handler(request: httpx.Request):
        visto["q"] = dict(request.url.params)
        return httpx.Response(200, json=_pagina([]))

    cfg = _cfg(monkeypatch, token, EDDYDATA_REQ_POR_S="20", EDDYDATA_TENTATIVAS="0")
    rel = _Relogio()
    cliente = ClienteEddydata(cfg, transport=httpx.MockTransport(handler), relogio=rel.agora, dormir=rel.dormir,
                              relogio_epoch=lambda: 50)
    cliente.get(cliente.caminho_lista("favorecidos", 1, 5), {"cpf_cnpj": "00.000.000/0001-91"})
    assert visto["q"]["cpf_cnpj"] == "00000000000191"
    assert "00000000000191" not in caplog.text and "00.000.000" not in caplog.text
    cliente.fechar()

    def estourou(_request):
        raise AssertionError("rede")

    cliente2 = ClienteEddydata(cfg, transport=httpx.MockTransport(estourou), relogio=rel.agora, dormir=rel.dormir,
                               relogio_epoch=lambda: 50)
    with pytest.raises(OperacaoProibida):
        cliente2.get(cliente2.caminho_lista("favorecidos", 1, 5), {"nome$ilike": "ZZTESTE"})
    cliente2.fechar()


def test_500_cita_filtro_de_cada_recurso(monkeypatch):
    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})
    mensagens = [
        ("(orgao.id)", "orgao.id"),
        ("(orgao.id,exercicio.id)", "orgao.id, exercicio.id"),
        ("(orgao_id,exercicio_id)", "orgao_id, exercicio_id"),
    ]
    fila = list(mensagens)

    def handler(_request):
        trecho, _esperado = fila.pop(0)
        texto = f"Condições obrigatórias não satisfeitas para essa chamada {trecho}"
        return httpx.Response(500, json={"payload": texto})

    cfg = _cfg(monkeypatch, token, EDDYDATA_TENTATIVAS="3", EDDYDATA_REQ_POR_S="20")
    rel = _Relogio()
    cliente = ClienteEddydata(cfg, transport=httpx.MockTransport(handler), relogio=rel.agora, dormir=rel.dormir,
                              relogio_epoch=lambda: 10)
    for _trecho, esperado in mensagens:
        with pytest.raises(ErroConfiguracao) as exc:
            cliente.get(cliente.caminho_lista("fichas-despesa", 1, 1))
        assert exc.value.filtros == esperado
    assert fila == []
    cliente.fechar()


def test_escopo_de_contrato_ficha_e_empenho(monkeypatch):
    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})
    chamadas = []

    def handler(request: httpx.Request):
        path = request.url.path
        q = dict(request.url.params)
        chamadas.append((path, q))
        if "planos-plurianuais" in path:
            return httpx.Response(200, json=_pagina([{
                "id": 7, "orgaos": [{"id": 4}],
            }]))
        if "/reservas-dotacao/" in path and "exercicio.id" not in q:
            return httpx.Response(200, json=_pagina([
                {"id": 70, "processo": "990012026", "licitacao_id": 501,
                 "exercicio": {"id": 97, "ano": 2026}},
                {"id": 71, "processo": "990012027", "licitacao_id": 502,
                 "exercicio": {"id": 102, "ano": 2027}},
            ]))
        return httpx.Response(200, json=_pagina([]))

    con = _conector(monkeypatch, token, handler, hoje=date(2027, 2, 1))
    s = con.abrir()
    try:
        con.ler_pagina(s, "contratos", None, ("id",), None, 5)
        con.ler_pagina(s, "fichas-despesa", None, ("id",), None, 5)
        con.ler_pagina(s, "empenhos", None, ("id",), None, 5)
    finally:
        s.close()

    contratos = [q for p, q in chamadas if "/contratos/" in p]
    fichas = [q for p, q in chamadas if "/fichas-despesa/" in p]
    empenhos = [q for p, q in chamadas if "/empenhos/" in p]
    assert contratos and all(q.get("orgao.id") == "4" and "exercicio.id" not in q for q in contratos)
    assert all("fornecedor" not in q.get("relations", "") and "favorecido" not in q.get("relations", "")
               for q in contratos)
    assert contratos[0]["relations"] == RELATIONS["contratos"] == "licitacao"
    assert fichas and {q["orgao_id"] for q in fichas} == {"4"}
    assert {q["exercicio_id"] for q in fichas} == {"97", "102"}
    assert all("orgao.id" not in q and "exercicio.id" not in q for q in fichas)
    assert empenhos and {q["orgao.id"] for q in empenhos} == {"4"}
    assert {q["exercicio.id"] for q in empenhos} == {"97", "102"}
    for _path, q in chamadas:
        assert q.get("exercicio.id") not in {"26", "27", "2026", "2027"}
        assert q.get("exercicio_id") not in {"26", "27", "2026", "2027"}
    amostra = [q for p, q in chamadas if "/reservas-dotacao/" in p and "exercicio.id" not in q]
    assert amostra and amostra[0]["relations"] == "exercicio" and "data_cadastro$ge" in amostra[0]


def test_escopo_vazio_nao_chama_o_recurso(monkeypatch):
    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})
    chamadas = []

    def handler(request: httpx.Request):
        chamadas.append(request.url.path)
        return httpx.Response(200, json=_pagina([]))

    con = _conector(monkeypatch, token, handler)
    s = con.abrir()
    try:
        with pytest.raises(ErroConfiguracao, match=r"\(orgao\.id\)"):
            con.ler_pagina(s, "contratos", None, ("id",), None, 5)
        with pytest.raises(ErroConfiguracao, match="orgao_id, exercicio_id"):
            con.ler_pagina(s, "fichas-despesa", None, ("id",), None, 5)
        with pytest.raises(ErroConfiguracao, match="orgao.id, exercicio.id"):
            con.ler_pagina(s, "empenhos", None, ("id",), None, 5)
    finally:
        s.close()
    assert not any(re.search(r"/(contratos|fichas-despesa|empenhos)/", p) for p in chamadas)


def test_mapa_de_exercicio_nao_chuta_o_ano():
    mapa = {22: 2022, 23: 2023, 97: 2026, 102: 2027}
    assert id_do_ano(mapa, 2022) == 22
    assert id_do_ano(mapa, 2023) == 23
    assert id_do_ano(mapa, 2026) == 97
    assert id_do_ano(mapa, 2027) == 102
    assert id_do_ano(mapa, 2024) is None
    assert id_do_ano(mapa, 2025) is None
    assert id_do_ano(mapa, 2026) not in (2026, 26)
    assert id_do_ano(mapa, 2027) not in (2027, 27)


def test_estado_pagina_ignora_total_e_nao_para_no_meio():
    meio = {"content": [{"id": 3}], "first": False, "last": False, "numberOfElements": 5, "size": 2, "totalPages": 3}
    itens, acabou = estado_pagina(meio, 2, 2)
    assert [x["id"] for x in itens] == [3] and acabou is False
    _itens, acabou_fim = estado_pagina({**meio, "content": [{"id": 4}, {"id": 5}], "last": True}, 3, 2)
    assert acabou_fim is True
    _itens, acabou_vazio = estado_pagina({**meio, "content": [], "numberOfElements": 5}, 4, 2)
    assert acabou_vazio is True


def test_paginacao_nao_duplica_nem_para_cedo(monkeypatch):
    """Página 0 ≡ 1, numberOfElements é o total, e a página do meio é curta."""
    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})
    monkeypatch.setenv("EDDYDATA_LIMITE_PAGINA", "2")
    pedidas = []

    def handler(request: httpx.Request):
        path = request.url.path
        if "planos-plurianuais" in path:
            return httpx.Response(200, json=_pagina([]))
        if "ppa-periodos" in path or "reservas-dotacao" in path:
            return httpx.Response(200, json=_pagina([]))
        m = re.search(r"/favorecidos/(\d+)/", path)
        assert m, path
        pagina = int(m.group(1))
        pedidas.append(pagina)
        blocos = {0: [1, 2], 1: [1, 2], 2: [3], 3: [4, 5]}
        ids = blocos.get(pagina, [])
        return httpx.Response(200, json={
            "content": [{"id": i, "nome": "ZZTESTE"} for i in ids],
            "first": pagina == 0,
            "last": pagina >= 3,
            "numberOfElements": 5,
            "size": 2,
            "totalPages": 3,
        })

    con = _conector(monkeypatch, token, handler)
    s = con.abrir()
    try:
        linhas = con.ler_pagina(s, "favorecidos", None, ("id",), None, 20)
    finally:
        s.close()
    assert [x["id"] for x in linhas] == ["1", "2", "3", "4", "5"]
    assert pedidas == [1, 2, 3]


def test_empenho_negativo_e_campos_reais():
    base = {
        "numero": 900, "data_empenho": "2026-06-18T03:00:00.000Z", "especie": "EMO",
        "processo": "ZZ99001/2026", "historico": "ZZTESTE", "tipo_empenho": "G",
        "favorecido": {"id": 8}, "ficha": {"id": 12}, "contrato": {"id": 30},
        "orgao": {"id": 4}, "exercicio": {"id": 97, "ano": 2026},
    }
    positivo = projeta("empenhos", {"id": 1, "valor_empenho": "7828.70", **base})
    anula = projeta("empenhos", {"id": 2, "valor_empenho": "-7828.70", "especie": "EOA", **base})
    centavo = projeta("empenhos", {"id": 3, "valor_empenho": "-0.69", "especie": "EOA", **base})
    for linha in (positivo, anula, centavo):
        assert linha["processo"] == "ZZ99001/2026"
        assert linha["historico"] == "ZZTESTE"
        assert linha["tipo_empenho"] == "G"
        assert linha["contrato_id"] == "30"
        assert linha["data"] == "2026-06-18"
    assert positivo["valor"] == "7828.70" and anula["valor"] == "-7828.70" and centavo["valor"] == "-0.69"
    assert empenho_liquido([positivo, anula, centavo]) == "-0.69"

    contrato = projeta("contratos", {
        "id": 30, "numero": "ZZTESTE-1", "objeto": "ZZTESTE", "valor_contrato": "1000.00",
        "data_inicio": "2026-05-18T03:00:00.000Z", "data_termino": "2027-02-17T03:00:00.000Z",
        "processo": "ZZ99001/2026", "fornecedor_id": 8, "licitacao_id": 501,
        "fornecedor": {"id": 99}, "favorecido": {"id": 77},
    })
    assert contrato["valor"] == "1000.00"
    assert contrato["vigencia_inicio"] == "2026-05-18" and contrato["vigencia_fim"] == "2027-02-17"
    assert contrato["fornecedor_id"] == "8" and contrato["favorecido_id"] == "8"
    assert contrato["processo"] == "ZZ99001/2026" and contrato["licitacao_id"] == "501"
    sem_plano = projeta("contratos", {"id": 31, "fornecedor": {"id": 99}, "valor_contrato": "1"})
    assert sem_plano["fornecedor_id"] is None and sem_plano["favorecido_id"] is None


def test_reserva_liquida_e_vinculo_por_processo():
    reserva = projeta("reservas-dotacao", {
        "id": 70, "processo": "990012026", "licitacao_id": 501, "tipo_reserva": "0", "ativo": True,
        "data_cadastro": "2026-05-06T11:26:39.045Z", "orgao": {"id": 4}, "exercicio": {"id": 97, "ano": 2026},
    })
    assert reserva["processo"] == "990012026" and reserva["licitacao_id"] == "501"
    assert "contrato_id" not in reserva and "favorecido_id" not in reserva
    item_a = projeta("reserva-dotacao-itens", {
        "id": 81, "reserva_id": 70, "ficha_id": 12, "valor_reservado": "100.00",
        "data_reserva": "2026-05-06T03:00:00.000Z",
    })
    item_b = projeta("reserva-dotacao-itens", {
        "id": 82, "reserva_id": 70, "ficha_id": 13, "valor_reservado": "40.00",
        "data_reserva": "2026-05-06T03:00:00.000Z",
    })
    estorno = projeta("reserva-dotacao-estornos", {
        "id": 91, "reserva_item_id": 81, "valor_estorno": "25.50", "data_estorno": "2026-06-18T03:00:00.000Z",
    })
    assert item_a["reserva_id"] == "70" and estorno["reserva_item_id"] == "81"
    assert reserva_liquida([item_a, item_b], [estorno]) == "114.50"
    assert reserva_liquida([item_a, item_b], []) == "140.00"
    contrato = {"id": "30", "processo": "ZZ99001/2026", "licitacao_id": "501", "fornecedor_id": "8"}
    outro = {"id": "80", "processo": "111112026", "licitacao_id": "9", "fornecedor_id": "8"}
    assert [c["id"] for c in vincula_reserva(reserva, [outro, contrato])] == ["30"]
    so_processo = {"id": "70", "processo": "990012026", "licitacao_id": None}
    assert vincula_reserva(so_processo, [{"id": "30", "processo": "ZZ99001/2026", "licitacao_id": "999"}])[0]["id"] == "30"
    assert vincula_reserva({"id": "1", "processo": "1", "licitacao_id": "1"}, [outro]) == []


def test_prata_grava_anulacao_e_reserva(db):
    ex = Execucao(tipo="amostra_conector", sistema="EDDYDATA", status="sucesso")
    db.add(ex)
    db.flush()

    def bronze(tabela, ident, dados):
        db.add(RegistroBronze(
            sistema_origem="EDDYDATA", tabela=tabela, id_origem=ident, ambiente_origem="cidade",
            dados=dados, hash=(ident + tabela)[:64].ljust(64, "a"), execucao_id=ex.id,
        ))

    bronze("empenhos", "1", {"id": "1", "numero": "900", "valor": "7828.70", "data": "2026-06-18",
                             "processo": "ZZ99001/2026", "contrato_id": "30", "historico": "ZZTESTE",
                             "tipo_empenho": "G", "ano": 2026})
    bronze("empenhos", "2", {"id": "2", "numero": "900", "valor": "-7828.70", "data": "2026-06-18",
                             "processo": "ZZ99001/2026", "contrato_id": "30", "historico": "ZZTESTE",
                             "tipo_empenho": "G"})
    bronze("empenhos", "3", {"id": "3", "numero": "900", "valor": "-0.69", "data": "2026-06-18",
                             "processo": "ZZ99001/2026", "contrato_id": "30", "historico": "ZZTESTE",
                             "tipo_empenho": "G"})
    bronze("contratos", "30", {"id": "30", "numero": "ZZTESTE-1", "objeto": "ZZTESTE", "valor": "1000.00",
                               "vigencia_inicio": "2026-05-18", "vigencia_fim": "2027-02-17",
                               "fornecedor_id": "8", "favorecido_id": "8", "processo": "ZZ99001/2026",
                               "licitacao_id": "501"})
    bronze("reservas-dotacao", "70", {"id": "70", "processo": "990012026", "licitacao_id": "501",
                                      "orgao_id": "4", "exercicio_id": "97", "ativo": True, "ano": 2026})
    bronze("reserva-dotacao-itens", "81", {"id": "81", "reserva_id": "70", "ficha_id": "12",
                                           "valor_reservado": "100.00", "data_reserva": "2026-05-06"})
    bronze("reserva-dotacao-itens", "82", {"id": "82", "reserva_id": "70", "ficha_id": "13",
                                           "valor_reservado": "40.00", "data_reserva": "2026-05-06"})
    bronze("reserva-dotacao-estornos", "91", {"id": "91", "reserva_item_id": "81", "valor_estorno": "25.50",
                                              "data_estorno": "2026-06-18"})
    db.flush()
    assert projetar(db)["linhas"] == 8
    emp = db.scalar(select(EddyEmpenho).where(EddyEmpenho.id_origem == "1"))
    assert emp.processo == "ZZ99001/2026" and emp.contrato_id == "30" and emp.historico == "ZZTESTE"
    assert emp.tipo_empenho == "G" and emp.valor == Decimal("7828.70")
    linhas = db.scalars(select(EddyEmpenho).where(EddyEmpenho.numero == "900")).all()
    assert empenho_liquido(linhas) == "-0.69"
    contrato = db.scalar(select(EddyContrato).where(EddyContrato.id_origem == "30"))
    assert contrato.fornecedor_id == "8" and contrato.processo == "ZZ99001/2026" and contrato.licitacao_id == "501"
    reserva = db.scalar(select(EddyReserva).where(EddyReserva.id_origem == "70"))
    assert reserva.processo == "990012026" and reserva.licitacao_id == "501"
    assert "contrato_id" not in EddyReserva.__table__.columns
    assert "favorecido_id" not in EddyReserva.__table__.columns
    itens = db.scalars(select(EddyReservaItem).where(EddyReservaItem.reserva_id == "70")).all()
    estornos = db.scalars(select(EddyReservaEstorno)).all()
    assert reserva_liquida(itens, estornos) == "114.50"
    ligados = vincula_reserva(
        {"processo": reserva.processo, "licitacao_id": reserva.licitacao_id},
        [{"id": contrato.id_origem, "processo": contrato.processo, "licitacao_id": contrato.licitacao_id}],
    )
    assert [c["id"] for c in ligados] == ["30"]


# Filtro visto em 500 ou em GET que cita a condição. O catálogo falha se a regra sumir.
_ESCOPO_CONHECIDO = {
    "unidades": ("ppa.id",),
    "departamentos": ("orgao.id",),
    "setores": ("orgao.id",),
    "empenhos": ("orgao.id", "exercicio.id"),
    "contratos": ("orgao.id",),
    "fichas-despesa": ("orgao_id", "exercicio_id"),
}
# liquidacoes, pagamentos e reservas: a auditoria GET 02/12 confirma os dois filtros.
_ESCOPO_MANTIDO = {
    "liquidacoes": ("orgao.id", "exercicio.id"),
    "pagamentos": ("orgao.id", "exercicio.id"),
    "reservas-dotacao": ("orgao.id", "exercicio.id"),
}


def _conector_mudo(cfg):
    def estourou(_request):
        raise AssertionError("rede")

    return EddydataConnector(cfg, transporte=httpx.MockTransport(estourou), hoje=date(2026, 12, 2))


def test_catalogo_com_escopo_conhecido_nao_sai_sem_filtro():
    """Percorre o catálogo. Recurso que exige escopo tem regra e não devolve chamada vazia."""
    assert set(_ESCOPO_CONHECIDO) <= RECURSOS_PERMITIDOS
    assert set(_ESCOPO_MANTIDO) <= RECURSOS_PERMITIDOS
    for recurso in sorted(RECURSOS_PERMITIDOS):
        if recurso in _ESCOPO_CONHECIDO:
            assert ESCOPO_OBRIGATORIO.get(recurso) == _ESCOPO_CONHECIDO[recurso], recurso
        elif recurso in _ESCOPO_MANTIDO:
            assert ESCOPO_OBRIGATORIO.get(recurso) == _ESCOPO_MANTIDO[recurso], recurso
    cfg = ConfigEddydata(
        base_url="https://eddy.example", subdominio="cidade", token="t", base_url_homolog=None,
        subdominio_homolog=None, usar_homolog=False, cidade="1", timeout_s=5, tentativas=0,
        req_por_s=20, limite_pagina=200, assinatura="nenhuma", exercicios_atras=1, carregar_almox=False,
    )
    con = _conector_mudo(cfg)
    cheio = type("S", (), {"ppas": [7701], "orgaos": [88011, 88012], "exercicios": [77025, 77026, 77027]})()
    vazio = type("S", (), {"ppas": [], "orgaos": [], "exercicios": []})()
    for recurso, obr in ESCOPO_OBRIGATORIO.items():
        assert recurso in RECURSOS_PERMITIDOS
        pares = con._escopos(cheio, recurso)
        assert pares and all(p and all(k in p and p[k] for k in obr) for p in pares)
        with pytest.raises(ErroConfiguracao, match="Condições obrigatórias") as exc:
            con._escopos(vazio, recurso)
        assert exc.value.filtros == ", ".join(obr)
    for recurso, (_pai, chave) in _FILHOS.items():
        assert recurso in RECURSOS_PERMITIDOS and chave
        con._coletar_ids = lambda _conn, _recurso: []
        assert con._escopos(cheio, recurso) == []
        con._coletar_ids = lambda _conn, _recurso: ["88011"]
        assert con._escopos(cheio, recurso) == [{chave: "88011"}]
    for recurso in SEM_ESCOPO:
        assert con._escopos(cheio, recurso) == [{}]
        assert con._escopos(vazio, recurso) == [{}]
    for recurso in IGNORADOS:
        assert con._escopos(cheio, recurso) == []
    with pytest.raises(ErroConfiguracao, match="classificação"):
        con._escopos(cheio, "fantasma")


def test_catalogo_todo_recurso_esta_classificado():
    """Cada recurso do catálogo tem exatamente uma classe: escopo, filho, sem escopo ou ignorável."""
    grupos = (set(ESCOPO_OBRIGATORIO), set(_FILHOS), set(SEM_ESCOPO), set(IGNORADOS))
    uniao: set[str] = set()
    for grupo in grupos:
        assert grupo <= set(RECURSOS_PERMITIDOS)
        assert uniao.isdisjoint(grupo)
        uniao |= grupo
    assert uniao == set(RECURSOS_PERMITIDOS)
    for recurso in RECURSOS_PERMITIDOS:
        assert sum(recurso in grupo for grupo in grupos) == 1, recurso


def test_sem_escopo_nao_recebe_orgao_nem_exercicio(monkeypatch):
    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})
    chamadas = []

    def handler(request: httpx.Request):
        path, q = request.url.path, dict(request.url.params)
        chamadas.append((path, q))
        if "planos-plurianuais" in path:
            return httpx.Response(200, json=_pagina([_base_descoberta()]))
        if any(f"/{nome}/" in path for nome in SEM_ESCOPO):
            return httpx.Response(200, json=_pagina(
                [{"id": 1, "codigo": "ZZ", "nome": "ZZTESTE", "descricao": "ZZTESTE"}]))
        return httpx.Response(200, json=_pagina([]))

    con = _conector(monkeypatch, token, handler, hoje=date(2026, 12, 2))
    s = con.abrir()
    try:
        for recurso in sorted(SEM_ESCOPO & set(COLUNAS_BRONZE)):
            con.ler_pagina(s, recurso, None, ("id",), None, 20)
    finally:
        s.close()
    for recurso in SEM_ESCOPO:
        vistas = [q for p, q in chamadas if f"/{recurso}/" in p]
        assert vistas, recurso
        for q in vistas:
            assert "orgao.id" not in q and "exercicio.id" not in q
            assert "orgao_id" not in q and "exercicio_id" not in q


def test_saldos_estoque_nao_chama_a_api(monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="sigpmf.conector.eddydata")
    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})

    def handler(request: httpx.Request):
        raise AssertionError(request.url.path)

    con = _conector(monkeypatch, token, handler, hoje=date(2026, 12, 2))
    s = con.abrir()
    try:
        assert con.ler_pagina(s, "saldos-estoque", None, ("id",), None, 20) == []
    finally:
        s.close()
    assert con.ler_amostra("saldos-estoque") == []
    assert con.motivo_ignorado("saldos-estoque") == MOTIVO_SALDOS_ESTOQUE
    assert MOTIVO_SALDOS_ESTOQUE in caplog.text
    assert token not in caplog.text and "Authorization" not in caplog.text


def test_outro_500_continua_erro(monkeypatch):
    """createQueryBuilder em outro recurso não é pulado."""
    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})

    def handler(request: httpx.Request):
        if "/recursos/" in request.url.path:
            return httpx.Response(500, json={"message": "createQueryBuilder is not a function"})
        if "planos-plurianuais" in request.url.path:
            return httpx.Response(200, json=_pagina([_base_descoberta()]))
        return httpx.Response(200, json=_pagina([]))

    con = _conector(monkeypatch, token, handler, hoje=date(2026, 12, 2))
    s = con.abrir()
    try:
        with pytest.raises(ErroEddydata, match="500"):
            con.ler_pagina(s, "recursos", None, ("id",), None, 5)
    finally:
        s.close()


def _handler_carga(token_proibido: str):
    chamadas = []

    def handler(request: httpx.Request):
        assert "saldos-estoque" not in request.url.path
        assert token_proibido not in str(request.url)
        chamadas.append(request.url.path)
        if "planos-plurianuais" in request.url.path:
            return httpx.Response(200, json=_pagina([_base_descoberta()]))
        return httpx.Response(200, json=_pagina(
            [{"id": 1, "codigo": "ZZ", "nome": "ZZTESTE", "descricao": "ZZTESTE"}]))

    return chamadas, handler


def test_amostra_registra_saldos_ignorado(db, monkeypatch, caplog):
    monkeypatch.setenv("EDDYDATA_CARREGAR_ALMOX", "true")
    caplog.set_level(logging.WARNING, logger="sigpmf.carga_conector")
    from app.services import carga_conector as cc
    assert "saldos-estoque" in cc.tabelas_do_conector("EDDYDATA")
    monkeypatch.delenv("EDDYDATA_CARREGAR_ALMOX", raising=False)
    assert "saldos-estoque" not in cc.tabelas_do_conector("EDDYDATA")
    monkeypatch.setenv("EDDYDATA_CARREGAR_ALMOX", "true")
    monkeypatch.setattr(cc.processamento, "reconstruir", lambda *a, **k: {"vinculos": 0})
    monkeypatch.setattr(cc.visao, "reconstruir", lambda *a, **k: {"cidadaos": 0})
    monkeypatch.setattr(cc, "tabelas_do_conector", lambda sistema: ["unidades", "saldos-estoque"])
    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})
    chamadas, handler = _handler_carga(token)
    con = _conector(monkeypatch, token, handler, hoje=date(2026, 12, 2))
    ex = cc.executar_amostra(db, "zz@aion.local", "eddydata", leitor=con)
    assert ex.status == "sucesso", ex.mensagem
    assert MOTIVO_SALDOS_ESTOQUE in (ex.mensagem or "")
    assert token not in (ex.mensagem or "") and token not in caplog.text
    aviso = db.scalar(select(Log).where(Log.execucao_id == ex.id, Log.nivel == "WARN",
                                         Log.mensagem == MOTIVO_SALDOS_ESTOQUE))
    assert aviso is not None
    assert not any("saldos-estoque" in p for p in chamadas)


def test_carga_completa_registra_saldos_ignorado(db, monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="sigpmf.carga_completa")
    from app.services import carga_completa as ccomp
    monkeypatch.setattr(ccomp.cc, "tabelas_do_conector", lambda sistema: ["unidades", "saldos-estoque"])
    monkeypatch.setattr(ccomp.recursos, "motivo_disco_cheio", lambda *a, **k: None)

    def camadas(db, ex, *a, **k):
        ex.status = "sucesso"
        ex.mensagem = "Carga completa de Eddydata concluída"
        ex.finalizado_em = datetime.now(UTC)
        db.commit()

    monkeypatch.setattr(ccomp, "_camadas", camadas)
    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})
    chamadas, handler = _handler_carga(token)
    con = _conector(monkeypatch, token, handler, hoje=date(2026, 12, 2))
    ex = Execucao(tipo="carga_completa_conector", sistema="EDDYDATA", status="em_andamento",
                  usuario="zz@aion.local", etapa="leitura", atualizado_em=datetime.now(UTC))
    db.add(ex)
    db.commit()
    ccomp._executa(db, ex, "eddydata", "EDDYDATA", con)
    db.refresh(ex)
    assert ex.status == "sucesso", ex.mensagem
    assert MOTIVO_SALDOS_ESTOQUE in (ex.mensagem or "")
    assert ex.erro_classe != "tabela_vazia"
    assert token not in (ex.mensagem or "") and token not in caplog.text
    aviso = db.scalar(select(Log).where(Log.execucao_id == ex.id, Log.nivel == "WARN",
                                         Log.mensagem == MOTIVO_SALDOS_ESTOQUE))
    assert aviso is not None
    assert not any("saldos-estoque" in p for p in chamadas)


def test_sem_escopo_recusa_filtro_de_orgao_e_exercicio():
    cfg = ConfigEddydata(
        base_url="https://eddy.example", subdominio="cidade", token="t", base_url_homolog=None,
        subdominio_homolog=None, usar_homolog=False, cidade="1", timeout_s=5, tentativas=0,
        req_por_s=20, limite_pagina=200, assinatura="nenhuma", exercicios_atras=1, carregar_almox=False,
    )
    con = _conector_mudo(cfg)
    for recurso in SEM_ESCOPO:
        for chave in ("orgao.id", "exercicio.id", "orgao_id", "exercicio_id"):
            with pytest.raises(OperacaoProibida, match="escopo proibido"):
                con._recusa_escopo_proibido(recurso, {chave: "88011"})
        con._recusa_escopo_proibido(recurso, {})
        con._recusa_escopo_proibido(recurso, {"relations": "contrato", "data$ge": "2026-01-01"})


def test_departamentos_e_setores_filtram_por_orgao(monkeypatch):
    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})
    chamadas = []

    def handler(request: httpx.Request):
        path, q = request.url.path, dict(request.url.params)
        chamadas.append((path, q))
        if "planos-plurianuais" in path:
            return httpx.Response(200, json=_pagina([{
                "id": 7701, "nome": "ZZTESTE PPA",
                "orgaos": [{"id": 88011, "nome": "ZZTESTE A"}, {"id": 88012, "nome": "ZZTESTE B"}],
            }]))
        if "/departamentos/" in path:
            return httpx.Response(200, json=_pagina(
                [{"id": 501, "codigo": "ZZ", "nome": "ZZTESTE", "orgao": {"id": 88011}}]))
        if "/setores/" in path:
            return httpx.Response(200, json=_pagina(
                [{"id": 601, "codigo": "ZZ", "nome": "ZZTESTE", "orgao": {"id": 88011}}]))
        return httpx.Response(200, json=_pagina([]))

    con = _conector(monkeypatch, token, handler, hoje=date(2026, 12, 2))
    s = con.abrir()
    try:
        departamentos = con.ler_pagina(s, "departamentos", None, ("id",), None, 20)
        setores = con.ler_pagina(s, "setores", None, ("id",), None, 20)
    finally:
        s.close()
    assert departamentos and all(x["nome"] == "ZZTESTE" for x in departamentos)
    assert setores and all(x["nome"] == "ZZTESTE" for x in setores)
    deps = [q for p, q in chamadas if "/departamentos/" in p]
    sets = [q for p, q in chamadas if "/setores/" in p]
    assert {q["orgao.id"] for q in deps} == {"88011", "88012"}
    assert {q["orgao.id"] for q in sets} == {"88011", "88012"}
    assert all("exercicio.id" not in q and "relations" not in q for q in deps)
    assert all("exercicio.id" not in q and "relations" not in q for q in sets)


def test_departamentos_e_setores_nao_pedem_relation_inexistente(monkeypatch):
    """A API de produção rejeita relations=unidade (departamentos) e
    relations=departamento (setores) com 500. O conector não deve pedi-las."""
    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})
    chamadas = []

    def handler(request: httpx.Request):
        path, q = request.url.path, dict(request.url.params)
        chamadas.append((path, q))
        if "planos-plurianuais" in path:
            return httpx.Response(200, json=_pagina([{
                "id": 7701, "nome": "ZZTESTE PPA",
                "orgaos": [{"id": 88011, "nome": "ZZTESTE A"}],
            }]))
        if "/departamentos/" in path or "/setores/" in path:
            if q.get("relations"):
                caminho = q["relations"]
                return httpx.Response(500, json={
                    "message": f"Relation with property path {caminho} in entity was not found.",
                })
            recurso = "departamentos" if "/departamentos/" in path else "setores"
            return httpx.Response(200, json=_pagina(
                [{"id": 501 if recurso == "departamentos" else 601,
                  "codigo": "ZZ", "nome": "ZZTESTE"}]))
        return httpx.Response(200, json=_pagina([]))

    con = _conector(monkeypatch, token, handler, hoje=date(2026, 12, 2))
    s = con.abrir()
    try:
        departamentos = con.ler_pagina(s, "departamentos", None, ("id",), None, 20)
        setores = con.ler_pagina(s, "setores", None, ("id",), None, 20)
    finally:
        s.close()
    assert departamentos and setores
    deps = [q for p, q in chamadas if "/departamentos/" in p]
    sets = [q for p, q in chamadas if "/setores/" in p]
    assert deps and sets
    assert all("relations" not in q for q in deps + sets)
    assert "departamentos" not in RELATIONS
    assert "setores" not in RELATIONS


def test_sem_orgao_departamentos_e_setores_nao_saem_sem_filtro(monkeypatch):
    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})
    chamadas = []

    def handler(request: httpx.Request):
        chamadas.append(request.url.path)
        return httpx.Response(200, json=_pagina([]))

    con = _conector(monkeypatch, token, handler, hoje=date(2026, 12, 2))
    s = con.abrir()
    try:
        for tabela in ("departamentos", "setores"):
            with pytest.raises(ErroConfiguracao, match=r"Condições obrigatórias não satisfeitas.*\(orgao\.id\)") as exc:
                con.ler_pagina(s, tabela, None, ("id",), None, 5)
            assert exc.value.filtros == "orgao.id"
    finally:
        s.close()
    assert not any(re.search(r"/(departamentos|setores)/", p) for p in chamadas)


def test_janela_padrao_inclui_ano_atual_mais_e_menos_um(monkeypatch):
    """2027 entra com id fictício. O id de produção não é usado neste teste."""
    monkeypatch.delenv("EDDYDATA_EXERCICIOS_ATRAS", raising=False)
    monkeypatch.delenv("EDDYDATA_EXERCICIOS_FRENTE", raising=False)
    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})
    hoje = date(2026, 12, 2)
    mapa = {77024: 2024, 77025: 2025, 77026: 2026, 77027: 2027, 77028: 2028}
    assert exercicios_no_intervalo(mapa, hoje, 1, 1) == [77025, 77026, 77027]
    assert 102 not in mapa and 97 not in mapa
    cfg = _cfg(monkeypatch, token)
    assert cfg.exercicios_atras == 1 and cfg.exercicios_frente == 1
    chamadas = []

    def handler(request: httpx.Request):
        path, q = request.url.path, dict(request.url.params)
        chamadas.append((path, q))
        if "planos-plurianuais" in path:
            return httpx.Response(200, json=_pagina([{
                "id": 7701, "nome": "ZZTESTE PPA",
                "orgaos": [{"id": 88011, "nome": "ZZTESTE"}],
                "exercicios": [{"id": i, "ano": a, "nome": "ZZTESTE"} for i, a in mapa.items()],
            }]))
        if "/empenhos/" in path:
            return httpx.Response(200, json=_pagina(
                [{"id": 1, "numero": "ZZTESTE", "valor_empenho": "1.00", "data_empenho": "2026-06-01"}]))
        return httpx.Response(200, json=_pagina([]))

    con = _conector(monkeypatch, token, handler, hoje=hoje)
    s = con.abrir()
    try:
        linhas = con.ler_pagina(s, "empenhos", None, ("id",), None, 5)
    finally:
        s.close()
    assert linhas and linhas[0]["numero"] == "ZZTESTE"
    vistos = {q["exercicio.id"] for p, q in chamadas if "/empenhos/" in p}
    assert vistos == {"77025", "77026", "77027"}
    assert "77024" not in vistos and "77028" not in vistos
    assert "102" not in vistos and "97" not in vistos

    monkeypatch.setenv("EDDYDATA_EXERCICIOS_FRENTE", "0")
    chamadas.clear()
    con2 = _conector(monkeypatch, token, handler, hoje=hoje)
    s2 = con2.abrir()
    try:
        con2.ler_pagina(s2, "empenhos", None, ("id",), None, 5)
    finally:
        s2.close()
    sem_frente = {q["exercicio.id"] for p, q in chamadas if "/empenhos/" in p}
    assert sem_frente == {"77025", "77026"}


def _base_descoberta():
    """PPA, órgãos e exercícios fictícios. Nenhum id de produção."""
    return {
        "id": 7701, "nome": "ZZTESTE PPA",
        "orgaos": [{"id": 88011, "nome": "ZZTESTE A"}, {"id": 88012, "nome": "ZZTESTE B"}],
        "exercicios": [
            {"id": 77025, "ano": 2025, "nome": "ZZTESTE"},
            {"id": 77026, "ano": 2026, "nome": "ZZTESTE"},
        ],
    }


def _params_do_recurso(monkeypatch, recurso, *, ppas=None, periodos=None, hoje=date(2026, 12, 2)):
    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})
    chamadas = []

    def handler(request: httpx.Request):
        path, q = request.url.path, dict(request.url.params)
        chamadas.append((path, q))
        if "planos-plurianuais" in path:
            return httpx.Response(200, json=_pagina(ppas if ppas is not None else [_base_descoberta()]))
        if "ppa-periodos" in path:
            return httpx.Response(200, json=_pagina(periodos or []))
        if f"/{recurso}/" in path:
            return httpx.Response(200, json=_pagina(
                [{"id": 1, "codigo": "ZZ", "nome": "ZZTESTE", "descricao": "ZZTESTE"}]))
        return httpx.Response(200, json=_pagina([]))

    con = _conector(monkeypatch, token, handler, hoje=hoje)
    s = con.abrir()
    try:
        linhas = con.ler_pagina(s, recurso, None, ("id",), None, 20)
    finally:
        s.close()
    queries = [q for p, q in chamadas if f"/{recurso}/" in p]
    return linhas, queries


def test_programas_filtram_por_ppa(monkeypatch):
    linhas, queries = _params_do_recurso(
        monkeypatch, "programas",
        periodos=[{"id": 7702, "anoInicial": 2026, "anoFinal": 2029, "nome": "ZZTESTE"}],
    )
    assert linhas and all(x["nome"] == "ZZTESTE" for x in linhas)
    assert queries == [{"ppa.id": "7701"}, {"ppa.id": "7702"}]


def test_rcms_filtram_por_orgao_e_exercicio(monkeypatch):
    linhas, queries = _params_do_recurso(monkeypatch, "rcms")
    assert [x["id"] for x in linhas]
    assert queries == [
        {"orgao.id": "88011", "exercicio.id": "77025"},
        {"orgao.id": "88011", "exercicio.id": "77026"},
        {"orgao.id": "88012", "exercicio.id": "77025"},
        {"orgao.id": "88012", "exercicio.id": "77026"},
    ]


def test_licitacoes_filtram_por_orgao(monkeypatch):
    linhas, queries = _params_do_recurso(monkeypatch, "licitacoes")
    assert [x["id"] for x in linhas]
    assert queries == [
        {"orgao.id": "88011", "relations": "orgao"},
        {"orgao.id": "88012", "relations": "orgao"},
    ]


def test_convenios_filtram_por_orgao(monkeypatch):
    linhas, queries = _params_do_recurso(monkeypatch, "convenios")
    assert [x["id"] for x in linhas]
    assert queries == [
        {"orgao.id": "88011", "relations": "favorecido"},
        {"orgao.id": "88012", "relations": "favorecido"},
    ]


def test_receitas_filtram_so_por_exercicio(monkeypatch):
    linhas, queries = _params_do_recurso(monkeypatch, "receitas")
    assert linhas and all(x["nome"] == "ZZTESTE" for x in linhas)
    assert queries == [{"exercicio.id": "77025"}, {"exercicio.id": "77026"}]

    token = _jwt({"id": 0, "iat": 1, "chave": _chave()})
    chamadas = []

    def handler(request: httpx.Request):
        chamadas.append(request.url.path)
        if "planos-plurianuais" in request.url.path:
            return httpx.Response(200, json=_pagina([{
                "id": 7701, "nome": "ZZTESTE PPA",
                "orgaos": [{"id": 88011, "nome": "ZZTESTE"}],
            }]))
        return httpx.Response(200, json=_pagina([]))

    con = _conector(monkeypatch, token, handler, hoje=date(2026, 12, 2))
    s = con.abrir()
    try:
        with pytest.raises(ErroConfiguracao, match=r"exercicio\.id") as exc:
            con.ler_pagina(s, "receitas", None, ("id",), None, 5)
        assert exc.value.filtros == "exercicio.id"
    finally:
        s.close()
    assert not any("/receitas/" in p for p in chamadas)


def test_fichas_receita_filtram_por_orgao_e_exercicio(monkeypatch):
    linhas, queries = _params_do_recurso(monkeypatch, "fichas-receita")
    assert linhas and all(x["descricao"] == "ZZTESTE" for x in linhas)
    assert queries == [
        {"orgao_id": "88011", "exercicio_id": "77025", "relations": "orgao,exercicio"},
        {"orgao_id": "88011", "exercicio_id": "77026", "relations": "orgao,exercicio"},
        {"orgao_id": "88012", "exercicio_id": "77025", "relations": "orgao,exercicio"},
        {"orgao_id": "88012", "exercicio_id": "77026", "relations": "orgao,exercicio"},
    ]


def test_acoes_filtram_por_ppa(monkeypatch):
    linhas, queries = _params_do_recurso(
        monkeypatch, "acoes",
        periodos=[{"id": 7702, "anoInicial": 2026, "anoFinal": 2029, "nome": "ZZTESTE"}],
    )
    assert linhas and all(x["nome"] == "ZZTESTE" for x in linhas)
    assert queries == [{"ppa.id": "7701"}, {"ppa.id": "7702"}]


def test_painel_soma_anulacao_do_empenho(db):
    db.add(EddyUnidade(id_origem="3", ambiente="cidade", nome="ZZTESTE", codigo="01"))
    db.add(EddyEmpenho(id_origem="1", ambiente="cidade", numero="900", valor=Decimal("7828.70"),
                       data=date(2026, 6, 18), unidade_id="3", processo="ZZ99001/2026", tipo_empenho="G"))
    db.add(EddyEmpenho(id_origem="2", ambiente="cidade", numero="900", valor=Decimal("-7828.70"),
                       data=date(2026, 6, 18), unidade_id="3", processo="ZZ99001/2026", tipo_empenho="G"))
    db.add(EddyEmpenho(id_origem="3", ambiente="cidade", numero="900", valor=Decimal("-0.69"),
                       data=date(2026, 6, 18), unidade_id="3", processo="ZZ99001/2026", tipo_empenho="G"))
    db.flush()
    corpo = painel(db, hoje=date(2026, 11, 30))
    assert corpo["por_secretaria"][0]["empenhado"] == "-0.69"

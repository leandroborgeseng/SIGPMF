"""Eddydata: só GET, sem rede real. Token, chave e valores de registro não aparecem no log."""
import base64
import json
import logging
from datetime import date
from pathlib import Path

import bcrypt
import httpx
import pytest
from sqlalchemy import func, select

from app.connectors.eddydata.cliente import (
    ClienteEddydata,
    ErroConfiguracao,
    FalhaCredencial,
    OperacaoProibida,
    checa_operacao,
    checa_query,
)
from app.connectors.eddydata.conector import EddydataConnector
from app.connectors.eddydata.config import ConfigEddydata
from app.connectors.eddydata.prata import avisos_esquema, mascara_cpf, projeta
from app.models.camadas import Cidadao, RegistroBronze
from app.models.controle import Agendamento, Execucao
from app.models.eddydata import EddyContrato, EddyEmpenho, EddyFavorecido, EddyFicha, EddyUnidade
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
            if path.endswith("/0/200"):
                return httpx.Response(200, json=[])
            if "contratos" in path:
                return httpx.Response(200, json=[{"id": 4, "numero": "A", "valor": "1"}])
            return httpx.Response(200, json=[])
        if "planos-plurianuais" in path or "ppa-periodos" in path:
            return httpx.Response(200, json=_pagina([]))
        if path.endswith("/0/200"):
            return httpx.Response(200, json=_pagina([{"id": 1}], first=False, last=False))
        return httpx.Response(200, json=_pagina([{"id": 9, "numero": "B", "valor": "2"}], first=True, last=True))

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
        if "planos-plurianuais" in request.url.path and request.url.path.endswith("/0/200"):
            item = {"id": 7, "anoInicial": 2025, "anoFinal": 2026,
                    "exercicios": [{"id": 15, "ano": 2026}, {"id": 14, "ano": 2025}, {"id": 9, "ano": 2020}],
                    "orgaos": [{"id": 4}, {"id": 8}]}
            return httpx.Response(200, json=_pagina([item]))
        if "ppa-periodos" in request.url.path:
            return httpx.Response(200, json=_pagina([]))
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
        if "planos-plurianuais" in request.url.path or "ppa-periodos" in request.url.path:
            return httpx.Response(200, json=_pagina([]))
        visto["q"] = dict(request.url.params)
        return httpx.Response(200, json=_pagina([{"id": 3, "numero": "1", "valor": "9"}]))

    con = _conector(monkeypatch, token, handler)
    s = con.abrir()
    try:
        con.ler_pagina(s, "contratos", None, ("id",), None, 10, desde=("dataInicio", "2026-01-01"))
    finally:
        s.close()
    assert visto["q"]["dataInicio$ge"] == "2026-01-01"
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


def test_agenda_desligada_e_revisao_0055(db):
    ag = db.scalar(select(Agendamento).where(Agendamento.conector == "eddydata"))
    assert ag is not None and ag.horario == "06:10" and ag.ativo is False and ag.ordem == 12
    from alembic.script import ScriptDirectory

    from tests.conftest import alembic_cfg
    script = ScriptDirectory.from_config(alembic_cfg())
    assert script.get_heads() == ["0055"]
    rev = script.get_revision("0055")
    assert rev.down_revision == "0054"
    texto = (BACKEND / "alembic/versions/0055_eddydata.py").read_text(encoding="utf-8").lower()
    assert " drop " not in texto and "delete " not in texto and "truncate" not in texto

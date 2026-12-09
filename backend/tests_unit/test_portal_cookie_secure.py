"""Secure do cookie franca_cidadao segue o HTTPS já resolvido.

HTTP grava o cookie sem Secure e /me responde 200. Scheme https, ou
X-Forwarded-Proto=https só quando o peer passa pelo ProxyHeadersMiddleware do
uvicorn (FORWARDED_ALLOW_IPS), grava com Secure. Cabeçalho de origem não
confiável não liga Secure. Cadastro e CPF são fictícios.
"""
import os
from datetime import date
from http.cookies import SimpleCookie

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite://")
os.environ.setdefault("JWT_SECRET", "somente-teste-cookie-portal-2026")

from unittest.mock import patch  # noqa: E402

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.db import get_db  # noqa: E402
from app.core.security import cria_token  # noqa: E402
from app.models.base import Base  # noqa: E402
from app.models.camadas import Cidadao, DadoGold, Identificador, Imovel, ImovelPossuidor, Lancamento  # noqa: E402
from app.models.controle import Auditoria, Usuario  # noqa: E402
from app.portal_cidadao.modelos import AcessoCidadao  # noqa: E402
from app.portal_cidadao.rotas import portal  # noqa: E402
from app.portal_cidadao.servico import COOKIE  # noqa: E402

# uvicorn/config.py: FORWARDED_ALLOW_IPS ausente → este padrão. O Dockerfile liga --proxy-headers.
PROXIES_PADRAO = "127.0.0.1,::1"
DADOS = {"cpf": "52998224725", "nascimento": "1985-05-12", "nome_mae": "Mae de Teste"}


def _morsel(resp):
    linhas = resp.headers.get_list("set-cookie")
    assert linhas, resp.headers
    jar = SimpleCookie()
    for linha in linhas:
        jar.load(linha)
    assert COOKIE in jar, linhas
    return jar[COOKIE]


def _secure(resp) -> bool:
    return bool(_morsel(resp)["secure"])


@pytest.fixture
def abrir():
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        execution_options={"schema_translate_map": {"controle": None, "silver": None, "gold": None}})
    Base.metadata.create_all(engine, tables=[x.__table__ for x in (
        AcessoCidadao, Auditoria, Usuario, Cidadao, Identificador, DadoGold, Imovel, ImovelPossuidor, Lancamento)])
    with Session(engine, expire_on_commit=False) as db:
        db.add(Cidadao(cidadao_id="pessoa-teste", nome="Pessoa Teste", data_nascimento=date(1985, 5, 12), falecido=False))
        db.add(Identificador(cidadao_id="pessoa-teste", tipo="cpf", valor="52998224725"))
        db.add(DadoGold(cidadao_id="pessoa-teste", dominio="identificacao", campo="nome_mae", valor="Mãe de Teste",
                        sistema="TESTE", mais_recente=True))
        db.add(DadoGold(cidadao_id="pessoa-teste", dominio="identificacao", campo="email", valor="teste@example.invalid",
                        sistema="TESTE", mais_recente=True))
        admin = Usuario(email="admin@teste.local", nome="Admin Teste", perfil="admin", senha_hash="somente-teste", ativo=True)
        db.add(admin)
        db.commit()
        headers_admin = {"Authorization": "Bearer " + cria_token(admin)}
    app = FastAPI()
    app.include_router(portal, prefix="/api")

    def banco():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_db] = banco

    def _abrir(*, base_url="http://testserver", client=("testclient", 50000), proxy=None, headers=None):
        asgi = app if proxy is None else ProxyHeadersMiddleware(app, trusted_hosts=proxy)
        return TestClient(asgi, base_url=base_url, client=client, headers=headers)

    yield _abrir, headers_admin
    engine.dispose()


@pytest.fixture
def smtp():
    with (
        patch("app.portal_cidadao.rotas.pronto", return_value=True),
        patch("app.portal_cidadao.servico.enviar_codigo", return_value=True) as envio,
    ):
        yield envio


def _entrar(client, via, admin, smtp):
    if via == "acesso-teste":
        resp = client.post("/api/portal/acesso-teste", json=DADOS, headers=admin)
    else:
        ident = client.post("/api/portal/identificar", json=DADOS)
        assert ident.status_code == 200, ident.text
        codigo = smtp.call_args.args[1]
        resp = client.post("/api/portal/confirmar", json={"desafio": ident.json()["desafio"], "codigo": codigo})
    assert resp.status_code == 200, resp.text
    return resp


def _atributos_de_sessao(resp):
    morsel = _morsel(resp)
    assert morsel["httponly"]
    assert morsel["samesite"] == "strict"
    assert morsel["path"] == "/api/portal"
    assert morsel["max-age"] == "900"
    return morsel


@pytest.mark.parametrize("via", ["acesso-teste", "confirmar"])
def test_http_grava_cookie_sem_secure_e_me_responde_200(abrir, smtp, via):
    novo, admin = abrir
    with novo() as client:
        resp = _entrar(client, via, admin, smtp)
        assert not _secure(resp)
        _atributos_de_sessao(resp)
        me = client.get("/api/portal/me")
        assert me.status_code == 200
        assert me.json()["nome"] == "Pessoa Teste"


@pytest.mark.parametrize("via", ["acesso-teste", "confirmar"])
def test_http_com_app_env_prod_continua_sem_secure(abrir, smtp, via, monkeypatch):
    monkeypatch.setattr(get_settings(), "app_env", "prod")
    novo, admin = abrir
    with novo() as client:
        resp = _entrar(client, via, admin, smtp)
        assert not _secure(resp)
        assert client.get("/api/portal/me").status_code == 200


@pytest.mark.parametrize("via", ["acesso-teste", "confirmar"])
def test_scheme_https_grava_cookie_secure(abrir, smtp, via):
    novo, admin = abrir
    with novo(base_url="https://testserver") as client:
        resp = _entrar(client, via, admin, smtp)
        assert _secure(resp)
        _atributos_de_sessao(resp)
        assert client.get("/api/portal/me").status_code == 200


@pytest.mark.parametrize("via", ["acesso-teste", "confirmar"])
def test_x_forwarded_proto_https_de_proxy_confiavel_grava_secure(abrir, smtp, via):
    novo, admin = abrir
    with novo(client=("127.0.0.1", 443), proxy=PROXIES_PADRAO, headers={"X-Forwarded-Proto": "https"}) as client:
        resp = _entrar(client, via, admin, smtp)
        assert _secure(resp)
        _atributos_de_sessao(resp)


def test_x_forwarded_proto_https_fora_da_lista_nao_liga_secure(abrir, smtp):
    novo, admin = abrir
    with novo(client=("203.0.113.50", 443), proxy=PROXIES_PADRAO, headers={"X-Forwarded-Proto": "https"}) as client:
        resp = _entrar(client, "acesso-teste", admin, smtp)
        assert not _secure(resp)
        assert client.get("/api/portal/me").status_code == 200


def test_cabecalho_https_sem_middleware_nao_liga_secure(abrir, smtp):
    """A aplicação não lê X-Forwarded-Proto. Só o scheme que o uvicorn já resolveu."""
    novo, admin = abrir
    with novo(client=("127.0.0.1", 443), headers={"X-Forwarded-Proto": "https"}) as client:
        resp = _entrar(client, "confirmar", admin, smtp)
        assert not _secure(resp)
        assert client.get("/api/portal/me").status_code == 200


def test_rede_em_forwarded_allow_ips_e_proxy_confiavel(abrir, smtp):
    novo, admin = abrir
    with novo(client=("192.0.2.10", 80), proxy="192.0.2.0/24", headers={"X-Forwarded-Proto": "https"}) as client:
        resp = _entrar(client, "acesso-teste", admin, smtp)
        assert _secure(resp)
    with novo(client=("198.51.100.10", 80), proxy="192.0.2.0/24", headers={"X-Forwarded-Proto": "https"}) as client:
        resp = _entrar(client, "acesso-teste", admin, smtp)
        assert not _secure(resp)


@pytest.mark.parametrize("via", ["acesso-teste", "confirmar"])
def test_logout_repete_o_secure_da_requisicao(abrir, smtp, via):
    novo, admin = abrir
    with novo() as client:
        _entrar(client, via, admin, smtp)
        me = client.get("/api/portal/me")
        assert me.status_code == 200
        saida = client.post("/api/portal/sair", headers={"X-Portal-CSRF": me.json()["csrf"]})
        assert saida.status_code == 200, saida.text
        assert not _secure(saida)
        assert _morsel(saida)["path"] == "/api/portal"
        assert client.get("/api/portal/me").status_code == 401
    with novo(base_url="https://testserver") as client:
        _entrar(client, via, admin, smtp)
        me = client.get("/api/portal/me")
        saida = client.post("/api/portal/sair", headers={"X-Portal-CSRF": me.json()["csrf"]})
        assert saida.status_code == 200, saida.text
        assert _secure(saida)


def _proxies_do_compose() -> str:
    """Valor que o compose de produção entrega ao uvicorn (FORWARDED_ALLOW_IPS)."""
    import re
    from pathlib import Path

    import yaml
    compose = yaml.safe_load((Path(__file__).resolve().parents[2] / "docker-compose.yml").read_text(encoding="utf-8"))
    bruto = str(compose["services"]["backend"]["environment"]["FORWARDED_ALLOW_IPS"])
    m = re.fullmatch(r"\$\{FORWARDED_ALLOW_IPS:-([^}]*)\}", bruto)
    return m.group(1) if m else bruto


@pytest.mark.parametrize("via", ["acesso-teste", "confirmar"])
def test_compose_nginx_na_rede_interna_liga_secure_com_https(abrir, smtp, via):
    """O peer do backend em produção é o nginx na rede do compose (faixa privada do Docker): https repassado vale."""
    novo, admin = abrir
    with novo(client=("172.18.0.7", 40000), proxy=_proxies_do_compose(), headers={"X-Forwarded-Proto": "https"}) as client:
        assert _secure(_entrar(client, via, admin, smtp))


def test_compose_origem_publica_nao_liga_secure_nem_vira_cliente(abrir, smtp):
    novo, admin = abrir
    with novo(client=("203.0.113.50", 443), proxy=_proxies_do_compose(),
              headers={"X-Forwarded-Proto": "https", "X-Forwarded-For": "198.51.100.9"}) as client:
        assert not _secure(_entrar(client, "acesso-teste", admin, smtp))


def test_compose_ip_real_vem_do_x_forwarded_for_do_proxy_interno(abrir, smtp):
    """nginx anexa o peer (Traefik) ao XFF; o uvicorn pula os confiáveis e o limite por IP enxerga o cliente final."""
    from fastapi import Request
    novo, _admin = abrir
    with novo(client=("172.18.0.7", 40000), proxy=_proxies_do_compose(),
              headers={"X-Forwarded-Proto": "https", "X-Forwarded-For": "198.51.100.9, 172.19.0.3"}) as client:
        def ip_teste(req: Request):
            return {"ip": req.client.host}

        client.app.app.add_api_route("/api/_ip_teste", ip_teste, methods=["GET"])
        assert client.get("/api/_ip_teste").json() == {"ip": "198.51.100.9"}

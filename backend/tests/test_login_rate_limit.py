"""POST /auth/login com limite de falhas por usuário e por IP (429 + Retry-After), mantendo a auditoria de falhas.

Sem controle/login_limite.py o 6º erro seguia dando 401 (sem teto): estes testes ficam vermelhos."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.models.controle import Auditoria
from app.portal_cidadao.modelos import AcessoCidadao
from tests.conftest import SENHA

LOGIN = "/api/auth/login"
USUARIO_REAL = "leitura@aion.local"


@pytest.fixture(autouse=True)
def limpa_limites():
    def _limpa():
        with SessionLocal() as db:
            db.execute(delete(AcessoCidadao).where(AcessoCidadao.tipo == "limite_login"))
            db.commit()
    _limpa()
    yield
    _limpa()


@pytest.fixture
def de_ip(client):
    """Cliente HTTP com IP de origem próprio (o TestClient padrão é 'testclient')."""
    from app.main import app
    criados = []

    def _novo(ip: str) -> TestClient:
        c = TestClient(app, client=(ip, 50000))
        criados.append(c)
        return c
    yield _novo


def _erro(c, usuario=USUARIO_REAL, senha="errada"):
    return c.post(LOGIN, json={"usuario": usuario, "senha": senha})


def _auditoria(acao, ip=None):
    with SessionLocal() as db:
        q = select(Auditoria).where(Auditoria.acao == acao)
        if ip:
            q = q.where(Auditoria.ip == ip)
        return list(db.scalars(q))


def test_usuario_bloqueia_apos_o_teto_com_429_e_retry_after(de_ip):
    teto = get_settings().login_max_falhas_usuario
    c = de_ip("198.51.100.21")
    for _ in range(teto):
        assert _erro(c).status_code == 401
    r = _erro(c)
    assert r.status_code == 429
    espera = int(r.headers["Retry-After"])
    assert 1 <= espera <= get_settings().login_janela_min * 60
    assert "Muitas tentativas" in r.json()["detail"]
    # senha certa também recebe 429 enquanto o bloqueio vale (senão não impediria a adivinhação)
    r2 = c.post(LOGIN, json={"usuario": USUARIO_REAL, "senha": SENHA})
    assert r2.status_code == 429 and "Retry-After" in r2.headers
    # o bloqueio é do usuário: outra origem também cai nele, e outro usuário segue entrando
    assert _erro(de_ip("198.51.100.22")).status_code == 429
    assert de_ip("198.51.100.23").post(LOGIN, json={"usuario": "operador@aion.local", "senha": SENHA}).status_code == 200


def test_falhas_continuam_auditadas_e_o_bloqueio_e_registrado_uma_vez(de_ip):
    teto = get_settings().login_max_falhas_usuario
    ip = "198.51.100.31"
    c = de_ip(ip)
    for _ in range(teto):
        assert _erro(c).status_code == 401
    for _ in range(3):
        assert _erro(c).status_code == 429
    falhas = _auditoria("login_falha", ip)
    assert len(falhas) == teto and all(f.usuario == USUARIO_REAL for f in falhas)  # 429 não é falha de credencial
    bloqueios = _auditoria("login_bloqueado", ip)
    assert len(bloqueios) == 1 and bloqueios[0].detalhe == {"por": "usuario"} and bloqueios[0].usuario is None


def test_ip_bloqueia_mesmo_variando_o_usuario(de_ip):
    teto = get_settings().login_max_falhas_ip
    c = de_ip("198.51.100.41")
    for i in range(teto):
        assert _erro(c, usuario=f"zzlimite{i}@aion.local").status_code == 401
    r = _erro(c, usuario="zzlimite-novo@aion.local")
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    assert c.post(LOGIN, json={"usuario": "admin@aion.local", "senha": SENHA}).status_code == 429
    assert any(b.detalhe == {"por": "ip"} for b in _auditoria("login_bloqueado", "198.51.100.41"))
    # outro IP não é afetado
    assert de_ip("198.51.100.42").post(LOGIN, json={"usuario": "admin@aion.local", "senha": SENHA}).status_code == 200


def test_login_correto_zera_o_contador_do_usuario(de_ip):
    teto = get_settings().login_max_falhas_usuario
    c = de_ip("198.51.100.51")
    for _ in range(teto - 1):
        assert _erro(c).status_code == 401
    assert c.post(LOGIN, json={"usuario": USUARIO_REAL, "senha": SENHA}).status_code == 200
    for _ in range(teto - 1):  # recomeçou do zero: ainda cabem teto-1 erros sem bloquear
        assert _erro(c).status_code == 401
    assert c.post(LOGIN, json={"usuario": USUARIO_REAL, "senha": SENHA}).status_code == 200


def test_janela_expirada_libera_e_comeca_do_zero(de_ip):
    from datetime import UTC, datetime, timedelta
    teto = get_settings().login_max_falhas_usuario
    c = de_ip("198.51.100.61")
    for _ in range(teto):
        _erro(c)
    assert _erro(c).status_code == 429
    with SessionLocal() as db:  # envelhece a janela
        for r in db.scalars(select(AcessoCidadao).where(AcessoCidadao.tipo == "limite_login")):
            r.expira_em = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
    assert c.post(LOGIN, json={"usuario": USUARIO_REAL, "senha": SENHA}).status_code == 200
    assert _erro(c).status_code == 401


def test_chave_nao_guarda_login_nem_ip_em_claro(de_ip):
    _erro(de_ip("198.51.100.71"), usuario="zzchave@aion.local")
    with SessionLocal() as db:
        linhas = list(db.scalars(select(AcessoCidadao).where(AcessoCidadao.tipo == "limite_login")))
    assert len(linhas) == 2
    for r in linhas:
        assert len(r.chave) == 64 and "zzchave" not in r.chave and "198.51" not in r.chave

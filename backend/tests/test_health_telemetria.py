"""Regressão do deploy de 04/12/2026 (db95d10): o /health devolvia 500 porque o opentelemetry-api 1.46.0,
dependência transitiva do fastapi==0.162.0 (sem pin), tornou keyword-only os argumentos de _logs.get_logger()
e moveu o ProxyLoggerProvider para opentelemetry.logs._internal. O FastAPI 0.162.0 chama
_logs.get_logger("fastapi", __version__, provider, schema_url=...) com argumentos posicionais e só reconhece
o provider não configurado pelo módulo antigo, então a telemetria nativa estourava TypeError em toda requisição.
Correção: opentelemetry-api==1.45.3 fixado em requirements.txt (a versão do build bom de e490728)."""

import os
from importlib.metadata import version
from pathlib import Path


def test_health_sem_erro_de_telemetria(client):
    for caminho in ("/health", "/api/health"):
        r = client.get(caminho)
        assert r.status_code == 200, (caminho, r.status_code, r.text[:200])
        assert r.json()["status"] == "ok"


def test_opentelemetry_api_fixado_em_1453():
    req = (Path(__file__).resolve().parents[1] / "requirements.txt").read_text(encoding="utf-8")
    linhas = [ln.strip() for ln in req.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    assert "opentelemetry-api==1.45.3" in linhas, "opentelemetry-api precisa ficar fixado em 1.45.3 (ver docstring)"
    assert version("opentelemetry-api") == "1.45.3"


def test_health_campo_commit_presente():
    """Campo 'commit' está presente no /health (None ou hex de 7-40 chars). Item 5 da lista de melhorias."""
    from app.main import create_app
    app = create_app()
    from fastapi.testclient import TestClient
    client = TestClient(app)
    r = client.get("/health")
    assert r.status_code == 200
    assert "commit" in r.json(), "Campo 'commit' ausente no /health"


def test_commit_sha_validacao():
    """_commit_sha() valida hex de 7-40 caracteres, alinhado com releitura_deploy.sha_deploy()."""
    from app.core.config import _commit_sha
    # Limpa variáveis de ambiente
    for var in ("SOURCE_COMMIT", "GIT_SHA", "SIGPMF_BUILD_SHA"):
        os.environ.pop(var, None)

    # Teste 1: sem variável
    assert _commit_sha() is None

    # Teste 2: SHA válido de 7 caracteres
    os.environ["SOURCE_COMMIT"] = "abc1234"
    assert _commit_sha() == "abc1234"

    # Teste 3: SHA válido de 40 caracteres
    os.environ["SOURCE_COMMIT"] = "a" * 40
    assert _commit_sha() == "a" * 40

    # Teste 4: SHA com menos de 7 caracteres (inválido)
    os.environ["SOURCE_COMMIT"] = "abc123"
    assert _commit_sha() is None

    # Teste 5: SHA com mais de 40 caracteres (inválido)
    os.environ["SOURCE_COMMIT"] = "a" * 41
    assert _commit_sha() is None

    # Teste 6: Caracteres não-hex (inválido)
    os.environ["SOURCE_COMMIT"] = "xyz!@#$"
    assert _commit_sha() is None

    # Teste 7: Maiúsculas são convertidas para minúsculas
    os.environ["SOURCE_COMMIT"] = "ABCDEF1234567"
    assert _commit_sha() == "abcdef1234567"

    # Teste 8: GIT_SHA como fallback
    os.environ.pop("SOURCE_COMMIT", None)
    os.environ["GIT_SHA"] = "1234567890abcdef"
    assert _commit_sha() == "1234567890abcdef"

    # Teste 9: SIGPMF_BUILD_SHA como último fallback
    os.environ.pop("GIT_SHA", None)
    os.environ["SIGPMF_BUILD_SHA"] = "fedcba0987654321"
    assert _commit_sha() == "fedcba0987654321"

    # Limpa
    for var in ("SOURCE_COMMIT", "GIT_SHA", "SIGPMF_BUILD_SHA"):
        os.environ.pop(var, None)

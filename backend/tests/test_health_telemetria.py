"""Regressão do deploy de 04/12/2026 (db95d10): o /health devolvia 500 porque o opentelemetry-api 1.46.0,
dependência transitiva do fastapi==0.162.0 (sem pin), tornou keyword-only os argumentos de _logs.get_logger()
e moveu o ProxyLoggerProvider para opentelemetry.logs._internal. O FastAPI 0.162.0 chama
_logs.get_logger("fastapi", __version__, provider, schema_url=...) com argumentos posicionais e só reconhece
o provider não configurado pelo módulo antigo, então a telemetria nativa estourava TypeError em toda requisição.
Correção: opentelemetry-api==1.45.3 fixado em requirements.txt (a versão do build bom de e490728)."""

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

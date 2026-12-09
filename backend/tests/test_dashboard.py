"""Testes do endpoint /api/dashboard, incluindo cache de contagens."""


def test_dashboard_200_estrutura_basica(client, tokens):
    """Dashboard devolve estrutura esperada com campos numéricos."""
    r = client.get("/api/dashboard", headers=tokens["admin"])
    assert r.status_code == 200, r.text
    d = r.json()
    # Estrutura básica sempre presente
    assert "sistemas" in d and isinstance(d["sistemas"], int)
    assert "tabelas" in d and isinstance(d["tabelas"], int)
    assert "bronze" in d and "registros" in d["bronze"]
    assert isinstance(d["bronze"]["registros"], int)
    assert "silver" in d and all(k in d["silver"] for k in ("cidadaos", "vinculos", "pendentes", "inconsistencias"))
    assert all(isinstance(d["silver"][k], int) for k in ("cidadaos", "vinculos", "pendentes", "inconsistencias"))
    assert "gold" in d and all(k in d["gold"] for k in ("cidadaos", "dados"))
    assert all(isinstance(d["gold"][k], int) for k in ("cidadaos", "dados"))
    # ultima_execucao pode ser None (nenhuma execução) ou dict
    assert "ultima_execucao" in d
    # contagens_atualizando pode estar ausente (cache quente) ou presente (cache frio ou atualizando)
    if "contagens_atualizando" in d:
        assert isinstance(d["contagens_atualizando"], bool)


def test_dashboard_cache_frio_devolve_zeros(monkeypatch):
    """Dashboard com cache frio (None) devolve 0 em todos os campos numéricos, mantendo compatibilidade com frontend."""
    from sqlalchemy import select

    from app.api.rotas import dashboard
    from app.core.db import SessionLocal
    from app.core.security import hash_senha
    from app.models.controle import Usuario
    from app.services import contagens_cache

    # Mock do obter para simular cache frio (retorna None, True)
    def obter_mock(db, nome, calcula):
        return None, True  # cache frio, atualizando

    monkeypatch.setattr(contagens_cache, "obter", obter_mock)

    db = SessionLocal()
    try:
        # Cria usuário admin temporário
        u = db.scalar(select(Usuario).where(Usuario.email == "zzteste-dashboard-cache@aion.local"))
        if not u:
            u = Usuario(email="zzteste-dashboard-cache@aion.local", nome="ZZTESTE Dashboard Cache",
                       perfil="admin", senha_hash=hash_senha("zzteste"))
            db.add(u)
            db.commit()

        # Chama o endpoint diretamente (cache frio mockado)
        resultado = dashboard(db)

        # Verifica que todos os campos numéricos são 0 (compatível com frontend)
        assert resultado["sistemas"] == 0
        assert resultado["tabelas"] == 0
        assert resultado["bronze"]["registros"] == 0
        assert resultado["silver"]["cidadaos"] == 0
        assert resultado["silver"]["vinculos"] == 0
        assert resultado["silver"]["pendentes"] == 0
        assert resultado["silver"]["inconsistencias"] == 0
        assert resultado["gold"]["cidadaos"] == 0
        assert resultado["gold"]["dados"] == 0

        # Verifica que contagens_atualizando está True
        assert resultado["contagens_atualizando"] is True

        # Verifica que ultima_execucao está presente (pode ser None)
        assert "ultima_execucao" in resultado

    finally:
        # Cleanup
        if u:
            db.execute(select(Usuario).where(Usuario.email == "zzteste-dashboard-cache@aion.local"))
            # Não apaga, pode ser usado por outros testes
        db.close()


def test_dashboard_sem_autenticacao_401(client):
    """Dashboard sem token devolve 401."""
    r = client.get("/api/dashboard")
    assert r.status_code == 401

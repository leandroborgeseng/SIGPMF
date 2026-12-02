"""Prazos do painel de secretaria (U-SEC-2, U-SEC-3, U-SEC-6). Dados ZZTESTE. Sem migration.

O escopo continua o de `escopo_do_usuario`: esta rota não cria outra regra de permissão.
"""
import uuid
from datetime import date, timedelta

from app.core.security import hash_senha
from app.models.controle import Usuario, UsuarioSecretaria
from app.paineis.prazos import TEXTO_PRIVACIDADE, montar_prazos
from app.plano_governo.modelo import PlanoGovernoEstado
from tests.conftest import SENHA

HOJE = date.today()
URL = "/api/paineis/prazos"

CONTEUDO = {"projects": [
    {"id": "zz1", "title": "ZZTESTE UBS sigilosa", "departmentId": "SAUDE", "due": "2026-12-01", "n": 2,
     "unidade": "UBS ZZTESTE", "milestones": [{"title": "ZZTESTE marco visivel", "due": "2026-11-01", "n": 8}]},
    {"id": "zz2", "title": "ZZTESTE educacao", "departmentId": "EDUCACAO", "due": "2026-12-15", "n": 20},
    {"id": "zz3", "title": "ZZTESTE sem data", "departmentId": "SAUDE", "due": ""},
]}


def _usuario(db, client, secretarias=()):
    email = f"zzteste-prazos-{uuid.uuid4().hex[:8]}@aion.local"
    u = Usuario(email=email, nome="ZZTESTE prazos", perfil="leitura", senha_hash=hash_senha(SENHA))
    db.add(u)
    db.commit()
    for s in secretarias:
        db.add(UsuarioSecretaria(usuario_id=u.id, secretaria=s, vigencia_inicio=HOJE - timedelta(days=10), cadastrado_por="admin@aion.local"))
    db.commit()
    r = client.post("/api/auth/login", json={"usuario": email, "senha": SENHA})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_sem_data_e_sem_fonte_e_grupo_pequeno_oculto():
    vazio = montar_prazos({"projects": [{"id": "z", "title": "ZZTESTE", "departmentId": "SAUDE", "due": ""}]}, "SAUDE", 5)
    assert vazio == {"estado": "sem_fonte", "itens": []}
    corpo = montar_prazos(CONTEUDO, "SAUDE", 5)
    assert corpo["estado"] == "ok"
    ids = [i["id"] for i in corpo["itens"]]
    assert ids == ["p-zz1-m-0", "p-zz1"]  # prazo mais antigo primeiro; educação e sem data ficam de fora
    oculto, visivel = corpo["itens"][1], corpo["itens"][0]
    assert oculto["suprimido"] is True and oculto["titulo"] == TEXTO_PRIVACIDADE and oculto["unidade"] is None
    assert "ZZTESTE UBS sigilosa" not in oculto["titulo"]
    assert visivel["titulo"] == "ZZTESTE marco visivel" and visivel["suprimido"] is False and visivel["n"] == 8


def test_api_respeita_o_escopo_e_nao_inventa_prazo(client, db):
    reg = db.get(PlanoGovernoEstado, 1)
    anterior = reg.conteudo if reg else None
    criado = reg is None
    if criado:
        reg = PlanoGovernoEstado(id=1, versao=0, conteudo=CONTEUDO)
        db.add(reg)
    else:
        reg.conteudo = CONTEUDO
    db.commit()
    try:
        sem = _usuario(db, client)
        assert client.get(URL, headers=sem).status_code == 403

        saude = _usuario(db, client, secretarias=("SAUDE",))
        negado = client.get(URL, params={"secretaria": "EDUCACAO"}, headers=saude)
        assert negado.status_code == 403

        r = client.get(URL, headers=saude)
        assert r.status_code == 200
        body = r.json()
        assert body["secretaria"] == "SAUDE" and body["escopo_unico"] is True
        assert body["nome_painel"] == "Saúde"
        assert body["k"] >= 5
        assert [i["id"] for i in body["itens"]] == ["p-zz1-m-0", "p-zz1"]
        assert body["itens"][1]["titulo"] == TEXTO_PRIVACIDADE
        assert all("ZZTESTE educacao" not in i["titulo"] for i in body["itens"])

        reg.conteudo = {"projects": [{"id": "zz0", "title": "ZZTESTE", "departmentId": "SAUDE", "due": ""}]}
        db.commit()
        sem_fonte = client.get(URL, headers=saude).json()
        assert sem_fonte["estado"] == "sem_fonte" and sem_fonte["itens"] == []
    finally:
        atual = db.get(PlanoGovernoEstado, 1)
        if criado and atual is not None:
            db.delete(atual)
        elif atual is not None:
            atual.conteudo = anterior
        db.commit()

"""Vínculo empresa↔cidadão confirmado por admin. CNPJ e CPF sintéticos, com DV, sem cadastro real."""
import pathlib
import uuid

from alembic.script import ScriptDirectory
from sqlalchemy import func, select

from app.genealogia.arvore import _indicadores
from app.genealogia.indice import Indice
from app.identity.cpf import digitos_verificadores
from app.identity.documento import cnpj_valido
from app.models.camadas import Cidadao, Identificador
from app.models.controle import Auditoria
from app.models.prata_modelo import CidadaoEmpresa
from tests.conftest import alembic_cfg

MOTIVO = "ZZTESTE ligacao de empresa ficticia"
RAIZ = pathlib.Path(__file__).resolve().parents[1]


def _cpf() -> str:
    base = f"{800000000 + (uuid.uuid4().int % 100000000):09d}"
    return base + digitos_verificadores(base)


def _cnpj() -> str:
    """Base 99.000.000/0001, dígitos calculados. Não é um CNPJ de empresa real."""
    base = "990000000001"

    def dv(parcial: str) -> str:
        pesos = list(range(len(parcial) - 7, 1, -1)) + list(range(9, 1, -1))
        resto = sum((ord(c) - 48) * p for c, p in zip(parcial, pesos, strict=True)) % 11
        return "0" if resto < 2 else str(11 - resto)

    d1 = dv(base)
    doc = base + d1 + dv(base + d1)
    assert cnpj_valido(doc)
    return doc


CNPJ = _cnpj()


def _cidadao(db) -> tuple[str, str]:
    cid = f"zzemp-{uuid.uuid4().hex[:16]}"
    cpf = _cpf()
    db.add(Cidadao(cidadao_id=cid, nome="ZZTESTE TITULAR EMPRESA"))
    db.add(Identificador(cidadao_id=cid, tipo="cpf", valor=cpf))
    db.commit()
    return cid, cpf


def _empresa_do_indicador(db, cid: str) -> dict:
    db.expire_all()
    indice = Indice()
    chave = indice.garante(nome="ZZTESTE TITULAR EMPRESA", cidadao_id=cid, origem=cid)
    return _indicadores(db, indice, [chave])[chave]["empresa"]


def _auditoria(db, cid: str) -> list[Auditoria]:
    db.expire_all()
    return list(db.scalars(select(Auditoria).where(
        Auditoria.alvo == f"cidadao:{cid}",
        Auditoria.acao.in_(("liga_cidadao_empresa", "desfaz_cidadao_empresa")),
    ).order_by(Auditoria.id)))


def test_migracao_0057_e_a_unica_ponta_e_so_aditiva():
    texto = (RAIZ / "alembic" / "versions" / "0057_cidadao_empresa_ativo.py").read_text(encoding="utf-8")
    assert "ADD COLUMN IF NOT EXISTS" in texto
    maius = texto.upper()
    for proibido in ("DROP ", "DELETE ", "TRUNCATE", "UPDATE "):
        assert proibido not in maius
    heads = ScriptDirectory.from_config(alembic_cfg()).get_heads()
    assert heads == ["0058"]  # 0058 é a ponta após PR #124 (índice GIN para busca por nome)


def test_nao_admin_recebe_403_e_cnpj_invalido_e_recusado(client, tokens, db):
    cid, cpf = _cidadao(db)
    corpo = {"cnpj": CNPJ, "motivo": MOTIVO}
    for perfil in ("leitura", "admin_lgpd", "operador"):
        r = client.post(f"/api/gold/cidadaos/{cid}/empresa", json=corpo, headers=tokens[perfil])
        assert r.status_code == 403, r.text
        assert CNPJ not in r.text and cpf not in r.text
    ruim = client.post(f"/api/gold/cidadaos/{cid}/empresa",
                       json={"cnpj": "11111111111111", "motivo": MOTIVO}, headers=tokens["admin"])
    assert ruim.status_code == 400, ruim.text
    assert "inválido" in ruim.text.lower() or "invalido" in ruim.text.lower()
    assert "11111111111111" not in ruim.text
    assert db.scalar(select(func.count()).select_from(CidadaoEmpresa).where(CidadaoEmpresa.cidadao_id == cid)) == 0


def test_ligar_e_desfazer_gravam_auditoria_e_o_indicador_muda(client, tokens, db):
    cid, cpf = _cidadao(db)
    corpo = {"cnpj": CNPJ, "motivo": MOTIVO}
    assert _empresa_do_indicador(db, cid)["tem"] is False
    liga = client.post(f"/api/gold/cidadaos/{cid}/empresa", json=corpo, headers=tokens["admin"])
    assert liga.status_code == 200, liga.text
    assert liga.json()["ativo"] is True
    assert CNPJ not in liga.text and cpf not in liga.text
    indicador = _empresa_do_indicador(db, cid)
    assert indicador["tem"] is True and "ISS" in indicador["fontes"]

    desfaz = client.request("DELETE", f"/api/gold/cidadaos/{cid}/empresa", json=corpo, headers=tokens["admin"])
    assert desfaz.status_code == 200, desfaz.text
    assert desfaz.json()["ativo"] is False
    assert CNPJ not in desfaz.text and cpf not in desfaz.text
    assert _empresa_do_indicador(db, cid)["tem"] is False

    linhas = _auditoria(db, cid)
    assert [a.acao for a in linhas] == ["liga_cidadao_empresa", "desfaz_cidadao_empresa"]
    for linha in linhas:
        assert linha.usuario == "admin@aion.local"
        assert linha.alvo == f"cidadao:{cid}"
        assert linha.criado_em is not None
        assert linha.detalhe["cnpj"] == CNPJ
        assert linha.detalhe["motivo"] == MOTIVO
        assert cpf not in str(linha.detalhe)
    ligacoes = list(db.scalars(select(CidadaoEmpresa).where(CidadaoEmpresa.cidadao_id == cid)))
    assert len(ligacoes) == 1 and ligacoes[0].ativo is False and ligacoes[0].removido_em is not None

    mascarado = f"{CNPJ[:2]}.{CNPJ[2:5]}.{CNPJ[5:8]}/{CNPJ[8:12]}-{CNPJ[12:]}"
    de_novo = client.post(f"/api/gold/cidadaos/{cid}/empresa", json={"cnpj": mascarado, "motivo": MOTIVO},
                          headers=tokens["admin"])
    assert de_novo.status_code == 200, de_novo.text
    db.expire_all()
    ligacoes = list(db.scalars(select(CidadaoEmpresa).where(CidadaoEmpresa.cidadao_id == cid)))
    assert len(ligacoes) == 1 and ligacoes[0].ativo is True
    assert _empresa_do_indicador(db, cid)["tem"] is True
    assert [a.acao for a in _auditoria(db, cid)] == [
        "liga_cidadao_empresa", "desfaz_cidadao_empresa", "liga_cidadao_empresa"]


def test_motivo_curto_depois_do_strip_vale_para_ligar_e_desfazer(client, tokens, db):
    """Espaço não conta. O texto gravado na auditoria já vem sem as pontas."""
    cid, cpf = _cidadao(db)
    url = f"/api/gold/cidadaos/{cid}/empresa"
    cab = tokens["admin"]
    for metodo in ("POST", "DELETE"):
        for motivo in ("     ", "  abc  "):
            r = client.request(metodo, url, json={"cnpj": CNPJ, "motivo": motivo}, headers=cab)
            assert r.status_code == 422, (metodo, motivo, r.text)
            assert CNPJ not in r.text and cpf not in r.text
    assert _auditoria(db, cid) == []

    corpo = {"cnpj": CNPJ, "motivo": "  motivo ok  "}
    liga = client.post(url, json=corpo, headers=cab)
    assert liga.status_code == 200, liga.text
    assert _auditoria(db, cid)[0].detalhe["motivo"] == "motivo ok"

    desfaz = client.request("DELETE", url, json=corpo, headers=cab)
    assert desfaz.status_code == 200, desfaz.text
    linhas = _auditoria(db, cid)
    assert [a.acao for a in linhas] == ["liga_cidadao_empresa", "desfaz_cidadao_empresa"]
    assert [a.detalhe["motivo"] for a in linhas] == ["motivo ok", "motivo ok"]

"""A ficha interna devolve o rótulo e preserva o código. Cadastro ZZTESTE, sem CPF."""
from sqlalchemy import delete

from app.models.camadas import CidadaoSistemas, DadoGold

CID = "zzteste-sexo-rotulo"


def test_ficha_devolve_rotulo_e_preserva_o_codigo(client, tokens, db):
    db.add(CidadaoSistemas(cidadao_id=CID, nome="ZZTESTE Pessoa", sistemas=["ZZTESTE"], dominios=["identificacao"]))
    db.add(DadoGold(cidadao_id=CID, dominio="identificacao", campo="sexo", valor=" 2 ",
                    sistema="ZZTESTE", mais_recente=True))
    db.add(DadoGold(cidadao_id=CID, dominio="identificacao", campo="nome", valor="ZZTESTE Pessoa",
                    sistema="ZZTESTE", mais_recente=True))
    db.commit()
    try:
        r = client.get(f"/api/gold/cidadaos/{CID}", headers=tokens["leitura"])
        assert r.status_code == 200, r.text
        dados = {d["campo"]: d for d in r.json()["dados"]}
        assert dados["sexo"]["valor"] == " 2 "
        assert dados["sexo"]["rotulo"] == "Feminino"
        assert "rotulo" not in dados["nome"]
        assert "Masculino" not in r.text
    finally:
        db.execute(delete(DadoGold).where(DadoGold.cidadao_id == CID))
        db.execute(delete(CidadaoSistemas).where(CidadaoSistemas.cidadao_id == CID))
        db.commit()

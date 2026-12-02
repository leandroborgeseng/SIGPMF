"""Especialidade sem nome no cadastro, e um segundo dicionário pronto para o DBA sem entrar na política."""
from sqlalchemy import delete

from app.connectors.sqlserver.politicas import SAUDE
from app.models.camadas import RegistroBronze
from app.models.controle import Execucao
from app.silver.fatos import nomes, percentual_sem_nome, rotulo_especialidade

COD = 990034
TABELA_DBA = "Dicionario_ZZTESTE"


def _bronze(db, ex_id, tabela, origem, dados):
    db.add(RegistroBronze(sistema_origem="SAUDE", tabela=tabela, id_origem=origem, dados=dados,
                          hash=f"zzteste-{tabela}-{origem}", execucao_id=ex_id, ambiente_origem="producao"))


def test_codigo_fora_do_dicionario_e_percentual():
    dic = {2: "Oftalmologia"}
    assert rotulo_especialidade(COD, dic) == f"Código {COD} (sem nome no cadastro)"
    assert percentual_sem_nome(10, 6) == 60.0
    assert percentual_sem_nome(4, 2) == 50.0
    assert percentual_sem_nome(0, 0) == 0.0


def test_primeira_tabela_vence_e_nao_entra_na_politica(db):
    assert TABELA_DBA not in SAUDE.colunas
    ex = Execucao(tipo="amostra_conector", sistema="SAUDE", status="sucesso", usuario="zzteste@aion.local")
    db.add(ex)
    db.flush()
    try:
        _bronze(db, ex.id, "Aux_Especialidades", f"ZZTESTE-ESP-{COD}", {"Codi_Espe": COD, "Desc_Espe": "Nome Aux ZZTESTE"})
        _bronze(db, ex.id, TABELA_DBA, f"ZZTESTE-ESP-DBA-{COD}", {"Codi_Espe": COD, "Desc_Espe": "Nome DBA ZZTESTE"})
        db.commit()
        padrao = nomes(db)["especialidades"]
        assert padrao[COD] == "Nome Aux ZZTESTE"
        assert rotulo_especialidade(990099, padrao) == "Código 990099 (sem nome no cadastro)"
        junto = nomes(db, [TABELA_DBA, "Aux_Especialidades"])["especialidades"]
        assert junto[COD] == "Nome DBA ZZTESTE"
        assert TABELA_DBA not in SAUDE.colunas
    finally:
        db.execute(delete(RegistroBronze).where(RegistroBronze.id_origem.like("ZZTESTE-ESP-%")))
        db.commit()

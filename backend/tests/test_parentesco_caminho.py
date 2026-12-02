"""Parentesco pelo caminho, com a família fictícia ZZTESTE. Sem documento real."""
from app.genealogia.arvore import _acrescenta_colaterais, arvore_de, montar
from app.genealogia.indice import Indice
from app.genealogia.provedores import Aresta
from app.genealogia.rotulos import atribuir_relacoes, compor, rotulo, sexo_codigo
from app.models.camadas import Cidadao, DadoGold
from app.portal_cidadao.ficha import genealogia

GERACAO = 90212

PESSOAS = (
    "ego", "pai", "mae", "avo_p", "ava_p", "avo_m", "ava_m", "irmao", "irma",
    "filho", "filha", "ex", "neto", "neta", "neto_sem",
)
NOMES = {
    "ego": "ZZTESTE EGO",
    "pai": "ZZTESTE PAI",
    "mae": "ZZTESTE MAE",
    "avo_p": "ZZTESTE AVO PATERNO",
    "ava_p": "ZZTESTE AVA PATERNA",
    "avo_m": "ZZTESTE AVO MATERNO",
    "ava_m": "ZZTESTE AVA MATERNA",
    "irmao": "ZZTESTE IRMAO",
    "irma": "ZZTESTE IRMA",
    "filho": "ZZTESTE FILHO",
    "filha": "ZZTESTE FILHA",
    "ex": "ZZTESTE EX",
    "neto": "ZZTESTE NETO",
    "neta": "ZZTESTE NETA",
    "neto_sem": "ZZTESTE NETO SEM SEXO",
}
# Código do cadastro: 1 = masculino, 2 = feminino.
SEXO = {
    "ego": "1", "pai": "1", "mae": "2",
    "avo_p": "1", "ava_p": "2", "avo_m": "1", "ava_m": "2",
    "irmao": "1", "irma": "2", "filho": "1", "filha": "2", "ex": "2",
    "neto": "1", "neta": "2",
}
ARESTAS = (
    ("ego", "pai", "pai"),
    ("ego", "mae", "mãe"),
    ("pai", "avo_p", "pai"),
    ("pai", "ava_p", "mãe"),
    ("mae", "avo_m", "pai"),
    ("mae", "ava_m", "mãe"),
    ("irmao", "pai", "pai"),
    ("irma", "mae", "mãe"),
    ("filho", "ego", "pai"),
    ("filha", "ego", "pai"),
    ("filho", "ex", "mãe"),
    ("neto", "filho", "pai"),
    ("neta", "filho", "pai"),
    ("neto_sem", "filho", "pai"),
)
ESPERADO = {
    "ZZTESTE PAI": "pai",
    "ZZTESTE MAE": "mãe",
    "ZZTESTE AVO PATERNO": "avô paterno",
    "ZZTESTE AVA PATERNA": "avó paterna",
    "ZZTESTE AVO MATERNO": "avô materno",
    "ZZTESTE AVA MATERNA": "avó materna",
    "ZZTESTE IRMAO": "irmão",
    "ZZTESTE IRMA": "irmã",
    "ZZTESTE FILHO": "filho",
    "ZZTESTE FILHA": "filha",
    "ZZTESTE EX": "cônjuge ou ex",
    "ZZTESTE NETO": "neto",
    "ZZTESTE NETA": "neta",
    "ZZTESTE NETO SEM SEXO": "neto ou neta",
}


def _cid(papel: str) -> str:
    return f"zzpar-{papel}"


def test_sexo_e_formas_neutras():
    assert sexo_codigo("1") == "M" and sexo_codigo(1) == "M" and sexo_codigo("M") == "M"
    assert sexo_codigo("2") == "F" and sexo_codigo("F") == "F" and sexo_codigo("feminino") == "F"
    assert sexo_codigo(None) is None and sexo_codigo("X") is None and sexo_codigo("") is None
    assert rotulo("genitor", None) == "genitor"
    assert rotulo("genitor", "M") == "pai" and rotulo("genitor", "F") == "mãe"
    assert rotulo("avo", None, lado="paterno") == "avô/avó paterno(a)"
    assert rotulo("avo", None, lado="materno") == "avô/avó materno(a)"
    assert rotulo("avo", "F", lado="paterno") == "avó paterna"
    assert rotulo("filho", None) == "filho ou filha"
    assert rotulo("neto", "M") == "neto" and rotulo("neto", "F") == "neta"
    assert rotulo("neto", None) == "neto ou neta"
    assert rotulo("irmao", None) == "irmão ou irmã"
    assert rotulo("conjuge", "F") == "cônjuge ou ex"
    assert compor("ego", "genitor") == "genitor"
    assert compor("genitor", "genitor") == "avo"
    assert compor("genitor", "filho") == "irmao"
    assert compor("filho", "filho") == "neto"
    assert compor("filho", "genitor") == "conjuge"


def _arvore_em_memoria():
    indice = Indice()
    chave = {}
    for papel in PESSOAS:
        chave[papel] = indice.garante(nome=NOMES[papel], cidadao_id=_cid(papel), origem=_cid(papel))
    arestas = [
        Aresta(chave[filho], chave[pai], "ascendente", "ZZTESTE", "forte", parentesco, 1.0, "zzteste")
        for filho, pai, parentesco in ARESTAS
    ]
    foco = chave["ego"]
    arv = arvore_de(foco, indice, arestas)
    _acrescenta_colaterais(arv)
    sexos = {chave[papel]: {"1": "M", "2": "F"}.get(SEXO.get(papel) or "") for papel in PESSOAS}
    nomes = {chave[papel]: NOMES[papel] for papel in PESSOAS}
    relacoes = atribuir_relacoes(foco, arv["ascendentes"], arv["descendentes"], arv["laterais"], sexos, nomes)
    cards = arv["ascendentes"] + arv["descendentes"] + arv["laterais"]
    por_nome = {nomes[item[1]]: relacoes[item[1]] for item in cards}
    niveis = {nomes[item[1]]: item[0] for item in cards}
    return por_nome, niveis


def test_familia_zzteste_rotula_cada_pessoa_em_memoria():
    rotulos, niveis = _arvore_em_memoria()
    assert rotulos == ESPERADO
    assert niveis["ZZTESTE AVA PATERNA"] == 2
    assert niveis["ZZTESTE PAI"] == 1
    assert niveis["ZZTESTE FILHO"] == 1
    assert niveis["ZZTESTE EX"] == 0
    assert niveis["ZZTESTE IRMAO"] == 0
    assert niveis["ZZTESTE NETO"] == 2 and rotulos["ZZTESTE NETO"] == "neto"
    assert niveis["ZZTESTE NETA"] == 2 and rotulos["ZZTESTE NETA"] == "neta"
    assert niveis["ZZTESTE NETO SEM SEXO"] == 2 and rotulos["ZZTESTE NETO SEM SEXO"] == "neto ou neta"


def test_familia_zzteste_rotula_cada_card(db):
    from sqlalchemy import text

    try:
        for papel in PESSOAS:
            db.add(Cidadao(cidadao_id=_cid(papel), nome=NOMES[papel]))
            if SEXO.get(papel):
                db.add(DadoGold(cidadao_id=_cid(papel), dominio="identificacao", campo="sexo", valor=SEXO[papel],
                                sistema="ZZTESTE", mais_recente=True))
        db.flush()
        db.execute(text("""
            INSERT INTO gold.genealogia_estado (id, geracao, populado_em)
            VALUES (1, :g, now())
            ON CONFLICT (id) DO UPDATE SET geracao = EXCLUDED.geracao, populado_em = EXCLUDED.populado_em
        """), {"g": GERACAO})
        for filho, pai, parentesco in ARESTAS:
            db.execute(text("""
                INSERT INTO gold.genealogia_arestas
                    (origem, destino, sentido, parentesco, forca, confianca, base, criterio, ativo, geracao)
                VALUES (:o, :d, 'ascendente', :p, 'forte', 0.99, 'ZZTESTE', 'zzteste', true, :g)
            """), {"o": _cid(filho), "d": _cid(pai), "p": parentesco, "g": GERACAO})
        db.flush()

        portal = genealogia(db, _cid("ego"))
        assert portal["estado"] == "ok", portal
        assert {p["nome"]: p["parentesco"] for p in portal["parentes"]} == ESPERADO
        assert all(set(p) == {"nome", "parentesco"} for p in portal["parentes"])

        arv = montar(db, _cid("ego"))
        cards = arv["ascendentes"] + arv["descendentes"] + arv["laterais"]
        assert {c["pessoa"]["nome"]: c["relacao"] for c in cards} == ESPERADO
        assert len(cards) == len(ESPERADO)
        ava = next(c for c in arv["ascendentes"] if c["pessoa"]["nome"] == "ZZTESTE AVA PATERNA")
        assert ava["nivel"] == 2 and ava["relacao"] == "avó paterna"
        assert any(a["parentesco"] == "mãe" for a in ava["arestas"])
        ex = next(c for c in arv["laterais"] if c["pessoa"]["nome"] == "ZZTESTE EX")
        assert ex["relacao"] == "cônjuge ou ex"
    finally:
        db.rollback()


def test_sem_sexo_o_portal_usa_a_forma_neutra(db):
    from sqlalchemy import text

    try:
        db.add(Cidadao(cidadao_id="zzpar-sem-ego", nome="ZZTESTE SEM SEXO EGO"))
        db.add(Cidadao(cidadao_id="zzpar-sem-mae", nome="ZZTESTE SEM SEXO MAE"))
        db.flush()
        db.execute(text("""
            INSERT INTO gold.genealogia_estado (id, geracao, populado_em)
            VALUES (1, :g, now())
            ON CONFLICT (id) DO UPDATE SET geracao = EXCLUDED.geracao, populado_em = EXCLUDED.populado_em
        """), {"g": GERACAO + 1})
        db.execute(text("""
            INSERT INTO gold.genealogia_arestas
                (origem, destino, sentido, parentesco, forca, confianca, base, criterio, ativo, geracao)
            VALUES ('zzpar-sem-ego', 'zzpar-sem-mae', 'ascendente', 'mãe', 'forte', 0.90, 'ZZTESTE', 'zzteste', true, :g)
        """), {"g": GERACAO + 1})
        db.flush()
        portal = genealogia(db, "zzpar-sem-ego")
        assert portal["parentes"] == [{"nome": "ZZTESTE SEM SEXO MAE", "parentesco": "genitor"}]
    finally:
        db.rollback()

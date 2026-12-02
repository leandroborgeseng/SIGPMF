"""Anomalias da árvore com dados fictícios ZZTESTE. Nada é apagado."""
from pathlib import Path

from sqlalchemy import text

from app.genealogia.arvore import arvore_de, montar
from app.genealogia.indice import Indice
from app.genealogia.provedores import Aresta
from app.genealogia.rotulos import LIMITE_FILHOS_HOMONIMO, genitores_fracos
from app.models.camadas import Cidadao, DadoGold
from app.portal_cidadao.ficha import genealogia

RAIZ = Path(__file__).resolve().parents[2]
SQL = RAIZ / "backend" / "sql" / "relatorios" / "anomalias_genealogia.sql"
GERACAO = 90214


def test_limite_e_a_escolha_do_genitor_de_maior_confianca():
    assert LIMITE_FILHOS_HOMONIMO == 50
    fracos = genitores_fracos([
        ("zzano-mae-forte", "mae", 0.91),
        ("zzano-mae-fraca", "mae", 0.40),
        ("zzano-pai-a", "pai", 0.20),
        ("zzano-pai-b", "pai", 0.20),
    ])
    assert fracos == {
        "zzano-mae-fraca": "possível mãe",
        "zzano-pai-b": "possível pai",
    }

    indice = Indice()
    ego = indice.garante(nome="ZZTESTE HUB MEM", cidadao_id="zzano-mem-hub", origem="zzano-mem-hub")
    arestas = []
    for i in range(LIMITE_FILHOS_HOMONIMO - 1):
        filho = indice.garante(nome=f"ZZTESTE FILHO MEM {i:02d}", cidadao_id=f"zzano-mem-a{i:02d}",
                               origem=f"zzano-mem-a{i:02d}")
        arestas.append(Aresta(filho, ego, "ascendente", "ZZTESTE", "fraco", "filho", 0.80, "zzteste"))
    abaixo = arvore_de(ego, indice, arestas)
    assert len(abaixo["descendentes"]) == LIMITE_FILHOS_HOMONIMO - 1
    assert ego not in abaixo["hubs"]

    extra = indice.garante(nome="ZZTESTE FILHO MEM EXTRA", cidadao_id="zzano-mem-extra", origem="zzano-mem-extra")
    arestas.append(Aresta(extra, ego, "ascendente", "ZZTESTE", "fraco", "filho", 0.01, "zzteste"))
    no_limite = arvore_de(ego, indice, arestas)
    assert len(no_limite["descendentes"]) == LIMITE_FILHOS_HOMONIMO
    assert no_limite["hubs"][ego] == 0


def _estado(db, geracao: int) -> None:
    db.execute(text("""
        INSERT INTO gold.genealogia_estado (id, geracao, populado_em)
        VALUES (1, :g, now())
        ON CONFLICT (id) DO UPDATE SET geracao = EXCLUDED.geracao, populado_em = EXCLUDED.populado_em
    """), {"g": geracao})


def _aresta(db, origem: str, destino: str, parentesco: str, confianca: float, geracao: int) -> None:
    db.execute(text("""
        INSERT INTO gold.genealogia_arestas
            (origem, destino, sentido, parentesco, forca, confianca, base, criterio, ativo, geracao)
        VALUES (:o, :d, 'ascendente', :p, 'fraco', :c, 'ZZTESTE', 'zzteste', true, :g)
    """), {"o": origem, "d": destino, "p": parentesco, "c": confianca, "g": geracao})


def _consultas() -> list[str]:
    bruto = SQL.read_text(encoding="utf-8")
    baixo = bruto.lower()
    for palavra in ("drop", "delete", "truncate", "update", "insert", "cpf", "telefone", "email"):
        assert palavra not in baixo, palavra
    consultas = [t.strip() for t in bruto.split(";") if "select" in t.lower()]
    assert len(consultas) == 3
    return consultas


def _linhas(db, consulta: str) -> dict[str, int]:
    return {r.cidadao_id: int(r.total) for r in db.execute(text(consulta))}


def test_duas_maes_e_dois_pais_ficam_so_a_de_maior_confianca(db):
    geracao = GERACAO
    pessoas = {
        "zzano-ego": ("ZZTESTE EGO ANOMALIA", None),
        "zzano-mae-forte": ("ZZTESTE MAE FORTE", "2"),
        "zzano-mae-fraca": ("ZZTESTE MAE FRACA", "2"),
        "zzano-pai-forte": ("ZZTESTE PAI FORTE", "1"),
        "zzano-pai-fraco": ("ZZTESTE PAI FRACO", "1"),
    }
    try:
        for cid, (nome, sexo) in pessoas.items():
            db.add(Cidadao(cidadao_id=cid, nome=nome))
            if sexo:
                db.add(DadoGold(cidadao_id=cid, dominio="identificacao", campo="sexo", valor=sexo,
                                sistema="ZZTESTE", mais_recente=True))
        db.flush()
        _estado(db, geracao)
        _aresta(db, "zzano-ego", "zzano-mae-forte", "mãe", 0.91, geracao)
        _aresta(db, "zzano-ego", "zzano-mae-fraca", "mãe", 0.40, geracao)
        _aresta(db, "zzano-ego", "zzano-pai-forte", "pai", 0.88, geracao)
        _aresta(db, "zzano-ego", "zzano-pai-fraco", "pai", 0.30, geracao)
        db.flush()
        antes = db.scalar(text("SELECT count(*) FROM gold.genealogia_arestas WHERE geracao = :g"), {"g": geracao})

        portal = genealogia(db, "zzano-ego")
        assert portal["estado"] == "ok", portal
        assert {p["nome"]: p["parentesco"] for p in portal["parentes"]} == {
            "ZZTESTE MAE FORTE": "mãe",
            "ZZTESTE MAE FRACA": "possível mãe",
            "ZZTESTE PAI FORTE": "pai",
            "ZZTESTE PAI FRACO": "possível pai",
        }

        arv = montar(db, "zzano-ego")
        cards = {c["pessoa"]["nome"]: c for c in arv["ascendentes"]}
        assert set(cards) == set(pessoas[c][0] for c in pessoas if c != "zzano-ego")
        assert all(c["nivel"] == 1 for c in cards.values())
        assert cards["ZZTESTE MAE FORTE"]["relacao"] == "mãe"
        assert cards["ZZTESTE MAE FORTE"].get("possivel") is not True
        fraca = cards["ZZTESTE MAE FRACA"]
        assert fraca["relacao"] == "possível mãe"
        assert fraca["possivel"] is True and fraca["fraca"] is True and fraca["marca"] == "possivel"
        assert cards["ZZTESTE PAI FORTE"]["relacao"] == "pai"
        pai = cards["ZZTESTE PAI FRACO"]
        assert pai["relacao"] == "possível pai"
        assert pai["possivel"] is True and pai["fraca"] is True and pai["marca"] == "possivel"
        depois = db.scalar(text("SELECT count(*) FROM gold.genealogia_arestas WHERE geracao = :g"), {"g": geracao})
        assert antes == depois == 4

        maes, pais, _hubs = _consultas()
        assert _linhas(db, maes)["zzano-ego"] == 2
        assert _linhas(db, pais)["zzano-ego"] == 2
    finally:
        db.rollback()


def test_no_com_50_filhos_ou_mais_e_sinalizado_e_cortado(db):
    geracao = GERACAO + 1
    hub = "zzano-hub"
    total = LIMITE_FILHOS_HOMONIMO + 5
    try:
        db.add(Cidadao(cidadao_id=hub, nome="ZZTESTE HUB"))
        db.add(Cidadao(cidadao_id="zzano-alto", nome="ZZTESTE FILHO ALTO"))
        db.add(Cidadao(cidadao_id="zzano-oculto", nome="ZZTESTE FILHO OCULTO"))
        for i in range(total - 2):
            db.add(Cidadao(cidadao_id=f"zzano-f{i:02d}", nome=f"ZZTESTE FILHO {i:02d}"))
        db.flush()
        _estado(db, geracao)
        _aresta(db, "zzano-alto", hub, "filho", 0.99, geracao)
        _aresta(db, "zzano-oculto", hub, "filho", 0.01, geracao)
        for i in range(total - 2):
            _aresta(db, f"zzano-f{i:02d}", hub, "filho", 0.80, geracao)
        db.flush()
        antes = db.scalar(text("SELECT count(*) FROM gold.genealogia_arestas WHERE geracao = :g"), {"g": geracao})

        arv = montar(db, hub)
        assert arv["suspeito_homonimo"] is True
        assert arv["filhos_ocultos"] == 5
        assert arv["foco"]["suspeito_homonimo"] is True
        assert arv["foco"]["filhos_ocultos"] == 5
        assert len(arv["descendentes"]) == LIMITE_FILHOS_HOMONIMO
        nomes = {c["pessoa"]["nome"] for c in arv["descendentes"]}
        assert "ZZTESTE FILHO ALTO" in nomes
        assert "ZZTESTE FILHO OCULTO" not in nomes
        assert all(c["suspeito_homonimo"] is False for c in arv["descendentes"])

        portal = genealogia(db, hub)
        assert portal["estado"] == "ok", portal
        assert len(portal["parentes"]) == LIMITE_FILHOS_HOMONIMO
        portal_nomes = {p["nome"] for p in portal["parentes"]}
        assert "ZZTESTE FILHO ALTO" in portal_nomes
        assert "ZZTESTE FILHO OCULTO" not in portal_nomes

        depois = db.scalar(text("SELECT count(*) FROM gold.genealogia_arestas WHERE geracao = :g"), {"g": geracao})
        assert antes == depois == total

        _maes, _pais, hubs = _consultas()
        assert _linhas(db, hubs)[hub] == total
    finally:
        db.rollback()

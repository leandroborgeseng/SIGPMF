"""ANALYZE da geração nova antes do vínculo fraco, e o resultado da árvore em fixture ZZTESTE.

Nomes e CPFs são fictícios (série 901, DV calculado). Nada aqui é de uma pessoa real.
"""
from sqlalchemy import text

from app.bronze.ingestao import ingere
from app.genealogia.materializar import materializar
from app.identity.cpf import digitos_verificadores
from app.models.camadas import Cidadao, Identificador
from app.models.controle import Execucao

MARCA = "7F3A"
MAE = f"ZZTESTE Maria Única {MARCA}"
FILHO = f"ZZTESTE Filho Exato {MARCA}"
CANDIDATA = f"ZZTESTE ANA PAULA SOUZA {MARCA}"
SIMILAR = f"ZZTESTE ANA PAULA {MARCA}"
HOMONIMO = f"ZZTESTE OLIVIA DUPLICADA {MARCA}"
AMBIGUO = f"ZZTESTE Filho Olivia {MARCA}"


def cpf_ficticio(n: int) -> str:
    base = f"{901000000 + n:09d}"
    return base + digitos_verificadores(base)


def _nota_similar(db, texto: str, nome: str, usar_trgm: bool) -> tuple[float, str]:
    """Mesma regra do passo similar: pg_trgm ≥ 0,90 vale 0,55; senão Jaccard ≥ 0,75 vale 0,50."""
    norm = text("SELECT gold.nome_norm(:t)")
    a = db.scalar(norm, {"t": texto})
    b = db.scalar(norm, {"t": nome})
    jac = float(db.scalar(text("SELECT gold.jaccard_tokens(:a, :b)"), {"a": a, "b": b}))
    sim = float(db.scalar(text("SELECT similarity(CAST(:a AS text), CAST(:b AS text))"), {"a": a, "b": b})) if usar_trgm else 0.0
    if sim >= 0.90:
        return 0.55, "similaridade pg_trgm ≥ 0,90"
    assert jac >= 0.75, (a, b, jac, sim)
    return 0.50, "Jaccard de tokens ≥ 0,75"


def _arestas(db, origens: set[str], geracao: int) -> list[tuple]:
    rows = db.execute(text("""
        SELECT origem, destino, sentido, parentesco, forca, round(confianca::numeric, 2)::float8, base, criterio
          FROM gold.genealogia_arestas
         WHERE geracao = :g AND origem LIKE 'zzteste-%'
         ORDER BY origem, destino, parentesco, criterio
    """), {"g": geracao}).all()
    return [tuple(r) for r in rows if r[0] in origens]


def test_analyze_antes_do_similar_e_genealogia_zzteste_estavel(db, monkeypatch):
    """O ANALYZE da geração nova roda antes do SQL do passo similar, e a fixture ZZTESTE não muda de resultado."""
    cpf = {p: cpf_ficticio(n) for n, p in enumerate(("mae", "filho", "cand", "sim", "h1", "h2", "amb"))}
    cid = {
        "mae": "zzteste-mae-7f3a",
        "filho": "zzteste-filho-7f3a",
        "cand": "zzteste-cand-7f3a",
        "sim": "zzteste-sim-7f3a",
        "h1": "zzteste-h1-7f3a",
        "h2": "zzteste-h2-7f3a",
        "amb": "zzteste-amb-7f3a",
    }
    nomes = {
        "mae": MAE, "filho": FILHO, "cand": CANDIDATA, "sim": f"ZZTESTE Filho Similar {MARCA}",
        "h1": HOMONIMO, "h2": HOMONIMO, "amb": AMBIGUO,
    }
    ordem: list[str] = []
    original = db.execute

    def espia(sentenca, *args, **kwargs):
        sql = getattr(sentenca, "text", str(sentenca))
        if "ANALYZE gold.genealogia_pessoas" in sql:
            ordem.append("analyze_pessoas")
        elif "ANALYZE gold.genealogia_arestas" in sql:
            ordem.append("analyze_arestas")
        elif "jaccard_tokens" in sql:
            ordem.append("similar")
        return original(sentenca, *args, **kwargs)

    try:
        ex = Execucao(tipo="zzteste-genealogia", sistema="SAUDE", status="sucesso", usuario="zz@aion.local")
        db.add(ex)
        db.flush()
        for chave, nome in nomes.items():
            db.add(Cidadao(cidadao_id=cid[chave], nome=nome))
            db.add(Identificador(cidadao_id=cid[chave], tipo="cpf", valor=cpf[chave]))
        db.flush()
        ingere(db, "SAUDE", "pacientes", "Matricula", None, [
            {"Matricula": "zzteste-exato", "Nome": FILHO, "Cpf": cpf["filho"], "Mae": f"zzteste   maria única {MARCA.lower()}"},
            {"Matricula": "zzteste-sim", "Nome": nomes["sim"], "Cpf": cpf["sim"], "Mae": SIMILAR},
            {"Matricula": "zzteste-amb", "Nome": AMBIGUO, "Cpf": cpf["amb"], "Mae": HOMONIMO},
        ], ex.id, confirmar=False)
        monkeypatch.setattr(db, "execute", espia)
        primeira_geracao = materializar(db)

        def ultimo(evento: str) -> int:
            return len(ordem) - 1 - ordem[::-1].index(evento)

        primeiro_similar = ordem.index("similar")
        assert ordem.index("analyze_pessoas") < primeiro_similar
        assert ordem.index("analyze_arestas") < primeiro_similar
        assert ultimo("analyze_pessoas") > ultimo("similar")
        assert ultimo("analyze_arestas") > ultimo("similar")

        nota, criterio = _nota_similar(db, SIMILAR, CANDIDATA, primeira_geracao["trgm"])
        esperado = [
            (cid["filho"], cid["mae"], "ascendente", "mãe", "fraco", 0.70, "SAUDE", "nome normalizado idêntico"),
            (cid["sim"], cid["cand"], "ascendente", "mãe", "fraco", nota, "SAUDE", criterio),
        ]
        origens = {cid["filho"], cid["sim"], cid["amb"]}
        primeira = _arestas(db, origens, primeira_geracao["geracao"])
        assert primeira == esperado
        segunda_geracao = materializar(db)
        assert _arestas(db, origens, segunda_geracao["geracao"]) == primeira
    finally:
        db.rollback()

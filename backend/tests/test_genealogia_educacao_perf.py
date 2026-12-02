"""Filiação e responsáveis da EDUCACAO: mesmo resultado, plano sem Nested Loop em pes_id.

CPFs fictícios (série 610 e 620). Nada aqui é de uma pessoa real.
"""
import hashlib
import inspect
import json
import logging
import pathlib
from datetime import UTC, datetime

from sqlalchemy import text

from app.genealogia.materializar import SQL_ARESTA_FILIACAO, SQL_ARESTA_RESP, _fortes, materializar
from app.identity.cpf import digitos_verificadores
from app.models.camadas import Cidadao, EscolaAluno, EscolaResponsavel, Identificador
from app.models.controle import Execucao

RAIZ_BACKEND = pathlib.Path(__file__).resolve().parents[1]

# Oracle: o INSERT anterior à reescrita. A chave do DISTINCT ON era mais curta;
# base, sentido e força eram constantes, então o conjunto de arestas é o mesmo
# da chave completa de uq_gold_genealogia_aresta.
_LEGADO_FILIACAO = """
INSERT INTO gold.genealogia_arestas (
  origem, destino, sentido, parentesco, forca, confianca, base, criterio, fonte_atualizado_em, ativo, geracao)
SELECT DISTINCT ON (filho.cidadao_id, pai.cidadao_id, parentesco)
       filho.cidadao_id, pai.cidadao_id, 'ascendente', parentesco, 'forte', 1.0, 'EDUCACAO',
       criterio, filho.atualizado_origem_em, true, :g
  FROM (
    SELECT lower(dados->>'pes_id') AS pes_id, dados, atualizado_origem_em
      FROM (
        SELECT DISTINCT ON (id_origem) dados, atualizado_origem_em
          FROM bronze.registros
         WHERE sistema_origem = 'CORESSO' AND tabela = 'PES_Pessoa' AND quarentena IS NULL
         ORDER BY id_origem, id DESC
      ) u
     WHERE COALESCE(dados->>'pes_id', '') <> ''
  ) filho_raw
  JOIN (
    SELECT DISTINCT ON (pes_id) pes_id, cpf
      FROM (
        SELECT lower(dados->>'pes_id') AS pes_id, gold.cpf_valido_digitos(dados->>'psd_numero') AS cpf
          FROM (
            SELECT DISTINCT ON (id_origem) dados
              FROM bronze.registros
             WHERE sistema_origem = 'CORESSO' AND tabela = 'PES_PessoaDocumento' AND quarentena IS NULL
             ORDER BY id_origem, id DESC
          ) d
         WHERE (
           CASE WHEN dados->>'tdo_classe' ~ '^-?[0-9]+$' THEN (dados->>'tdo_classe')::int
                WHEN dados->>'tdo_classificacao' ~ '^-?[0-9]+$' THEN (dados->>'tdo_classificacao')::int
           END) = 1
      ) x
     WHERE cpf IS NOT NULL
     ORDER BY pes_id, cpf
  ) doc_filho ON doc_filho.pes_id = filho_raw.pes_id
  JOIN silver.identificadores ifilho ON ifilho.tipo = 'cpf' AND ifilho.valor = doc_filho.cpf
  JOIN LATERAL (
    SELECT filho_raw.pes_id, ifilho.cidadao_id, filho_raw.atualizado_origem_em, filho_raw.dados
  ) filho ON true
  JOIN (
    SELECT campo, parentesco, criterio FROM (VALUES
      ('pes_idFiliacaoMae', 'mãe', 'pes_idFiliacaoMae'),
      ('pes_idFiliacaoPai', 'pai', 'pes_idFiliacaoPai')
    ) v(campo, parentesco, criterio)
  ) lig ON COALESCE(filho.dados->>lig.campo, '') <> ''
  JOIN (
    SELECT DISTINCT ON (pes_id) pes_id, cpf FROM (
      SELECT lower(dados->>'pes_id') AS pes_id, gold.cpf_valido_digitos(dados->>'psd_numero') AS cpf
        FROM (
          SELECT DISTINCT ON (id_origem) dados
            FROM bronze.registros
           WHERE sistema_origem = 'CORESSO' AND tabela = 'PES_PessoaDocumento' AND quarentena IS NULL
           ORDER BY id_origem, id DESC
        ) d
       WHERE (
         CASE WHEN dados->>'tdo_classe' ~ '^-?[0-9]+$' THEN (dados->>'tdo_classe')::int
              WHEN dados->>'tdo_classificacao' ~ '^-?[0-9]+$' THEN (dados->>'tdo_classificacao')::int
         END) = 1
    ) x WHERE cpf IS NOT NULL
    ORDER BY pes_id, cpf
  ) doc_pai ON doc_pai.pes_id = lower(filho.dados->>lig.campo)
  JOIN silver.identificadores ipai ON ipai.tipo = 'cpf' AND ipai.valor = doc_pai.cpf
  JOIN LATERAL (SELECT ipai.cidadao_id) pai ON pai.cidadao_id <> filho.cidadao_id
 ORDER BY filho.cidadao_id, pai.cidadao_id, parentesco
ON CONFLICT ON CONSTRAINT uq_gold_genealogia_aresta DO UPDATE SET
  confianca = EXCLUDED.confianca, criterio = EXCLUDED.criterio,
  fonte_atualizado_em = EXCLUDED.fonte_atualizado_em, ativo = true, geracao = EXCLUDED.geracao
"""

_LEGADO_RESP = """
INSERT INTO gold.genealogia_arestas (
  origem, destino, sentido, parentesco, forca, confianca, base, criterio, fonte_atualizado_em, ativo, geracao)
SELECT DISTINCT ON (a.cidadao_id, i.cidadao_id, sentido, parentesco)
       a.cidadao_id, i.cidadao_id, sentido, parentesco, 'forte', 1.0, 'EDUCACAO',
       'CPF do responsável (ACA_AlunoResponsavel)', a.atualizado_em, true, :g
  FROM silver.escola_responsaveis r
  JOIN silver.escola_alunos a ON a.alu_id = r.alu_id
  JOIN silver.identificadores i ON i.tipo = 'cpf' AND i.valor = gold.cpf_valido_digitos(r.cpf)
  JOIN LATERAL (
    SELECT CASE
             WHEN r.tra_id = 1
               OR gold.nome_norm(r.tipo) LIKE '%MAE%'
               OR gold.nome_norm(r.tipo) LIKE '%PAI%'
               OR gold.nome_norm(r.tipo) LIKE '%FILIAC%'
             THEN 'ascendente' ELSE 'outro' END AS sentido,
           left(COALESCE(NULLIF(btrim(r.tipo), ''),
             CASE WHEN r.tra_id = 1
                    OR gold.nome_norm(r.tipo) LIKE '%MAE%'
                    OR gold.nome_norm(r.tipo) LIKE '%PAI%'
                    OR gold.nome_norm(r.tipo) LIKE '%FILIAC%'
                  THEN 'mãe/pai' ELSE 'responsável' END), 80) AS parentesco
  ) papel ON true
 WHERE r.excluido IS FALSE
   AND a.cidadao_id IS NOT NULL
   AND a.cidadao_id <> i.cidadao_id
 ORDER BY a.cidadao_id, i.cidadao_id, sentido, parentesco
ON CONFLICT ON CONSTRAINT uq_gold_genealogia_aresta DO UPDATE SET
  confianca = EXCLUDED.confianca, criterio = EXCLUDED.criterio,
  fonte_atualizado_em = EXCLUDED.fonte_atualizado_em, ativo = true, geracao = EXCLUDED.geracao
"""

_CHAVE = "DISTINCT ON (origem, destino, base, sentido, parentesco, forca)"
N_PESSOAS = 200_000
N_DOCS = 20_000


def cpf_ficticio(n: int, serie: int = 610_000_000) -> str:
    base = f"{serie + n:09d}"
    return base + digitos_verificadores(base)


def _arestas(db, prefixo: str) -> set[tuple]:
    rows = db.execute(text("""
        SELECT origem, destino, sentido, parentesco, forca, confianca::float8, base, criterio, fonte_atualizado_em
          FROM gold.genealogia_arestas
         WHERE origem LIKE :p
         ORDER BY origem, destino, sentido, parentesco, criterio
    """), {"p": prefixo + "%"}).all()
    return {tuple(r) for r in rows}


def _plano(db, sql: str) -> list:
    bruto = db.scalar(text("EXPLAIN (FORMAT JSON) " + sql), {"g": 1})
    if isinstance(bruto, str):
        return json.loads(bruto)
    if isinstance(bruto, (bytes, memoryview)):
        return json.loads(bytes(bruto))
    return bruto


def _nos(no: dict):
    yield no
    for filho in no.get("Plans") or []:
        yield from _nos(filho)


def _sem_nested_loop_no_pes_id(arvore: list) -> None:
    raiz = arvore[0]["Plan"]
    viu_juncao = False
    chaves = ("Hash Cond", "Merge Cond", "Join Filter", "Filter", "Index Cond", "Recheck Cond")
    for no in _nos(raiz):
        texto = " ".join(str(no[k]) for k in chaves if k in no).lower()
        if "pes_id" not in texto:
            continue
        assert no["Node Type"] != "Nested Loop", no
        if no["Node Type"] in ("Hash Join", "Merge Join"):
            viu_juncao = True
    assert viu_juncao, arvore


def test_materializar_analisa_pessoas_e_arestas(db):
    """Analisa pessoas e arestas da geração nova antes do vínculo fraco, e de novo no fim."""
    fonte = inspect.getsource(materializar)
    antes_fracas, _, depois_fracas = fonte.partition('_mede("fracas"')
    assert 'db.execute(text("ANALYZE gold.genealogia_pessoas"))' in antes_fracas
    assert 'db.execute(text("ANALYZE gold.genealogia_arestas"))' in antes_fracas
    assert 'db.execute(text("ANALYZE gold.genealogia_pessoas"))' in depois_fracas
    assert 'db.execute(text("ANALYZE gold.genealogia_arestas"))' in depois_fracas
    estado = db.execute(text(
        "SELECT geracao, arestas, segundos, trgm, populado_em FROM gold.genealogia_estado WHERE id = 1"
    )).one_or_none()
    antes = _contagem_analyze(db)
    geracao = None
    try:
        geracao = materializar(db)["geracao"]
        db.commit()
        depois = _contagem_analyze(db)
        for nome in ("genealogia_pessoas", "genealogia_arestas"):
            assert depois[nome] == antes[nome] + 2, nome
    finally:
        if geracao is not None:
            db.rollback()
            db.execute(text("DELETE FROM gold.genealogia_arestas WHERE geracao = :g"), {"g": geracao})
            db.execute(text("DELETE FROM gold.genealogia_pessoas WHERE geracao = :g"), {"g": geracao})
            if estado is None:
                db.execute(text("DELETE FROM gold.genealogia_estado WHERE id = 1 AND geracao = :g"), {"g": geracao})
            else:
                db.execute(text("""
                    UPDATE gold.genealogia_estado
                       SET geracao = :geracao, arestas = :arestas, segundos = :segundos,
                           trgm = :trgm, populado_em = :populado_em
                     WHERE id = 1
                """), estado._mapping)
            db.commit()


def _contagem_analyze(db) -> dict:
    rows = db.execute(text("""
        SELECT c.relname, pg_stat_get_analyze_count(c.oid)
          FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'gold'
           AND c.relname IN ('genealogia_pessoas', 'genealogia_arestas')
    """)).all()
    return {nome: int(qtd) for nome, qtd in rows}


def test_migracao_0053_so_altera_estatistica_e_indice(db):
    texto = (RAIZ_BACKEND / "alembic" / "versions" / "0053_registros_estatistica_pes_id.py").read_text(encoding="utf-8")
    maius = texto.upper()
    assert "DROP " not in maius and "DELETE " not in maius and "TRUNCATE" not in maius and "ANALYZE" not in maius
    assert "SET STATISTICS 1000" in maius
    assert "autocommit_block" in texto and "CONCURRENTLY" in texto
    assert 'down_revision = "0052"' in texto and 'revision = "0053"' in texto
    assert "lower(dados->>'pes_id')" in texto
    versao = db.scalar(text("SELECT version_num FROM controle.alembic_version"))
    assert int(versao) >= 53
    alvo = db.scalar(text("""
        SELECT attstattarget FROM pg_attribute
         WHERE attrelid = 'bronze.registros'::regclass AND attname = 'tabela'
    """))
    assert alvo == 1000
    definicao = db.scalar(text("""
        SELECT indexdef FROM pg_indexes
         WHERE schemaname = 'bronze' AND indexname = 'ix_bronze_registros_coresso_pes_id'
    """))
    assert definicao and "lower" in definicao and "CORESSO" in definicao and "quarentena IS NULL" in definicao
    assert _CHAVE in SQL_ARESTA_FILIACAO and _CHAVE in SQL_ARESTA_RESP


def test_educacao_filiacao_e_responsavel_equivalem_ao_sql_anterior(db, caplog):
    """Casos que o plano antigo tratava: caixa, classe, quarentena, CPF duplicado, responsável."""
    t0 = datetime(2024, 1, 15, 12, tzinfo=UTC)
    t_old = datetime(2023, 1, 1, tzinfo=UTC)
    t_new = datetime(2024, 6, 1, 15, tzinfo=UTC)
    t_alu = datetime(2024, 8, 1, 8, tzinfo=UTC)
    n = {
        "avo": 1, "mae": 2, "ego": 3, "pai": 4, "self": 5, "quar": 6, "blank": 7,
        "rg": 8, "prio": 9, "quar2": 10, "tutor": 11, "excl": 12, "longo": 13,
    }
    cpf = {k: cpf_ficticio(v) for k, v in n.items()}
    c20, c21 = cpf_ficticio(20), cpf_ficticio(21)
    menor = c20 if c20 < c21 else c21
    cid_filho = "zzedu-f20" if menor == c20 else "zzedu-f21"
    try:
        ex = Execucao(tipo="zzedu", sistema="CORESSO", status="sucesso", usuario="zz@aion.local")
        db.add(ex)
        db.flush()
        pessoas = [
            ("zz-avo", {"pes_id": "ZZ-Avo", "pes_nome": "ZZ EDU AVO"}, t0),
            ("zz-mae", {"pes_id": "zz-mae", "pes_nome": "ZZ EDU MAE", "pes_idFiliacaoMae": "ZZ-AVO"}, t0),
            ("zz-ego", {"pes_id": "zz-ego", "pes_nome": "ZZ EDU EGO",
                        "pes_idFiliacaoMae": "zz-mae", "pes_idFiliacaoPai": "zz-pai"}, t0),
            ("zz-filho", {"pes_id": "zz-filho", "pes_nome": "ZZ EDU FILHO VELHO", "pes_idFiliacaoMae": "zz-mae"}, t_old),
            ("zz-filho", {"pes_id": "zz-filho", "pes_nome": "ZZ EDU FILHO NOVO", "pes_idFiliacaoMae": "zz-ego"}, t_new),
            ("zz-sem", {"pes_id": "zz-sem", "pes_nome": "ZZ EDU SEM DOC", "pes_idFiliacaoMae": "zz-mae"}, t0),
            ("zz-rg", {"pes_id": "zz-rg", "pes_nome": "ZZ EDU RG", "pes_idFiliacaoMae": "zz-mae"}, t0),
            ("zz-prio", {"pes_id": "zz-prio", "pes_nome": "ZZ EDU PRIO", "pes_idFiliacaoMae": "zz-mae"}, t0),
            ("zz-self", {"pes_id": "zz-self", "pes_nome": "ZZ EDU SELF", "pes_idFiliacaoMae": "zz-self"}, t0),
            ("zz-quar", {"pes_id": "zz-quar", "pes_nome": "ZZ EDU QUAR", "pes_idFiliacaoMae": "zz-mae"}, t0),
        ]
        for id_origem, dados, quando in pessoas:
            _bronze(db, ex.id, "PES_Pessoa", id_origem, dados, quando)
        docs = [
            ("doc-avo", {"pes_id": "ZZ-Avo", "tdo_classe": 1, "psd_numero": cpf["avo"]}, t0, None),
            ("doc-mae", {"pes_id": "zz-mae", "tdo_classe": "1", "psd_numero": cpf["mae"]}, t0, None),
            ("doc-ego", {"pes_id": "zz-ego", "tdo_classe": 1, "psd_numero": cpf["ego"]}, t0, None),
            ("doc-pai", {"pes_id": "zz-pai", "tdo_classificacao": "1", "psd_numero": cpf["pai"]}, t0, None),
            ("doc-f20", {"pes_id": "zz-filho", "tdo_classe": 1, "psd_numero": c20}, t0, None),
            ("doc-f21", {"pes_id": "zz-filho", "tdo_classe": 1, "psd_numero": c21}, t0, None),
            ("doc-frg", {"pes_id": "zz-filho", "tdo_classe": 4, "psd_numero": cpf["rg"]}, t0, None),
            ("doc-sem", {"pes_id": "zz-sem", "tdo_classe": 1, "psd_numero": "111.111.111-11"}, t0, None),
            ("doc-rg", {"pes_id": "zz-rg", "tdo_classe": 4, "psd_numero": cpf["rg"]}, t0, None),
            ("doc-prio", {"pes_id": "zz-prio", "tdo_classe": 2, "tdo_classificacao": 1, "psd_numero": cpf["prio"]}, t0, None),
            ("doc-self", {"pes_id": "zz-self", "tdo_classe": 1, "psd_numero": cpf["self"]}, t0, None),
            ("doc-quar", {"pes_id": "zz-quar", "tdo_classe": 1, "psd_numero": cpf["quar"]}, t_old, None),
            ("doc-quar", {"pes_id": "zz-quar", "tdo_classe": 1, "psd_numero": cpf["quar2"]}, t_new, None),
        ]
        for id_origem, dados, quando, quarentena in docs:
            _bronze(db, ex.id, "PES_PessoaDocumento", id_origem, dados, quando, quarentena)
        db.execute(text("""
            UPDATE bronze.registros SET quarentena = 'chave_nula'
             WHERE id = (
               SELECT max(id) FROM bronze.registros
                WHERE sistema_origem = 'CORESSO' AND tabela = 'PES_PessoaDocumento' AND id_origem = 'doc-quar'
             )
        """))
        pessoas_cpf = {
            "avo": cpf["avo"], "mae": cpf["mae"], "ego": cpf["ego"], "pai": cpf["pai"],
            "self": cpf["self"], "quar": cpf["quar"], "quar2": cpf["quar2"],
            "f20": c20, "f21": c21, "blank": cpf["blank"], "rg": cpf["rg"], "prio": cpf["prio"],
            "tutor": cpf["tutor"], "excl": cpf["excl"], "longo": cpf["longo"],
        }
        for nome, numero in pessoas_cpf.items():
            cid = f"zzedu-{nome}"
            db.add(Cidadao(cidadao_id=cid, nome=f"ZZ EDU {nome}"))
            db.add(Identificador(cidadao_id=cid, tipo="cpf", valor=numero))
        db.add(EscolaAluno(alu_id=91001, nome="ZZ EDU EGO", cpf=cpf["ego"], cidadao_id="zzedu-ego",
                           status_vinculo="vinculado", atualizado_em=t_alu))
        db.add(EscolaAluno(alu_id=91002, nome="ZZ EDU SEM CID", status_vinculo="quarentena", cidadao_id=None))
        resp = [
            (1, 1, "Mãe", cpf["mae"], False),
            (2, None, "Pai", cpf["pai"], False),
            (3, 2, "Tio", cpf["avo"], False),
            (4, 1, "Tutor", cpf["tutor"], False),
            (5, 1, "   ", cpf["blank"], False),
            (6, 1, "Mãe", cpf["excl"], True),
            (7, 9, "Vizinho", "000", False),
            (8, 9, "X" * 90, cpf["longo"], False),
            (9, 2, "Tio", cpf["ego"], False),
        ]
        for alr, tra, tipo, numero, excluido in resp:
            db.add(EscolaResponsavel(alu_id=91001, alr_id=alr, tra_id=tra, tipo=tipo, cpf=numero, excluido=excluido))
        db.add(EscolaResponsavel(alu_id=91002, alr_id=1, tra_id=1, tipo="Mãe", cpf=cpf["mae"], excluido=False))
        db.flush()

        db.execute(text("SAVEPOINT zzedu_eq"))
        db.execute(text(_LEGADO_FILIACAO), {"g": 1})
        db.execute(text(_LEGADO_RESP), {"g": 1})
        legado = _arestas(db, "zzedu-")
        db.execute(text("ROLLBACK TO SAVEPOINT zzedu_eq"))
        _fortes(db, 1)
        novo = _arestas(db, "zzedu-")
        assert novo == legado
        assert novo == _esperado(cpf, c20, c21, cid_filho, t0, t_new, t_alu)

        with caplog.at_level(logging.INFO, logger="app.genealogia.materializar"):
            materializar(db)
        texto = caplog.text
        for passo in ("passo=pessoas", "passo=fortes", "passo=fracas", "passo=educacao_doc",
                      "passo=educacao_filiacao_temp", "passo=forte_educacao_filiacao",
                      "passo=educacao_resp_temp", "passo=forte_educacao_responsavel"):
            assert passo in texto
        for numero in cpf.values():
            assert numero not in texto
        assert _arestas(db, "zzedu-") == novo
    finally:
        db.rollback()


def _esperado(cpf, c20, c21, cid_filho, t0, t_new, t_alu) -> set[tuple]:
    crit_resp = "CPF do responsável (ACA_AlunoResponsavel)"

    def filha(origem, destino, parentesco, criterio, fonte):
        return (origem, destino, "ascendente", parentesco, "forte", 1.0, "EDUCACAO", criterio, fonte)

    def resp(destino, sentido, parentesco):
        return ("zzedu-ego", destino, sentido, parentesco, "forte", 1.0, "EDUCACAO", crit_resp, t_alu)

    return {
        filha("zzedu-mae", "zzedu-avo", "mãe", "pes_idFiliacaoMae", t0),
        filha("zzedu-ego", "zzedu-mae", "mãe", "pes_idFiliacaoMae", t0),
        filha("zzedu-ego", "zzedu-pai", "pai", "pes_idFiliacaoPai", t0),
        filha(cid_filho, "zzedu-ego", "mãe", "pes_idFiliacaoMae", t_new),
        filha("zzedu-quar", "zzedu-mae", "mãe", "pes_idFiliacaoMae", t0),
        resp("zzedu-mae", "ascendente", "Mãe"),
        resp("zzedu-pai", "ascendente", "Pai"),
        resp("zzedu-avo", "outro", "Tio"),
        resp("zzedu-tutor", "ascendente", "Tutor"),
        resp("zzedu-blank", "ascendente", "mãe/pai"),
        resp("zzedu-longo", "outro", "X" * 80),
    }


def _bronze(db, ex, tabela, id_origem, dados, quando, quarentena=None) -> None:
    bruto = json.dumps(dados, ensure_ascii=False, sort_keys=True)
    db.execute(text("""
        INSERT INTO bronze.registros (
            sistema_origem, tabela, id_origem, dados, hash, execucao_id, atualizado_origem_em, quarentena
        ) VALUES (
            'CORESSO', :tabela, :id_origem, CAST(:dados AS jsonb), :hash, :ex, :quando, :quarentena
        )
    """), {
        "tabela": tabela, "id_origem": id_origem, "dados": bruto,
        "hash": hashlib.sha256(f"{tabela}|{id_origem}|{bruto}|{quando.isoformat()}|{quarentena}".encode()).hexdigest(),
        "ex": ex, "quando": quando, "quarentena": quarentena,
    })


def test_plano_filiacao_20k_docs_200k_pessoas_sem_nested_loop(db, caplog):
    """Volume da produção no join (20 mil documentos, 200 mil pessoas). Plano por pes_id e tempo do INSERT."""
    try:
        db.execute(text("SET LOCAL statement_timeout = 0"))
        ex = Execucao(tipo="zzedperf", sistema="CORESSO", status="sucesso", usuario="zz@aion.local")
        db.add(ex)
        db.flush()
        db.execute(text("""
            CREATE FUNCTION pg_temp.zz_cpf(n int) RETURNS text
            LANGUAGE plpgsql AS $$
            DECLARE
              d text := lpad((620000000 + n)::text, 9, '0');
              i int;
              soma int;
              dv int;
              passo int;
            BEGIN
              FOR passo IN 1..2 LOOP
                soma := 0;
                FOR i IN 1..length(d) LOOP
                  soma := soma + substr(d, i, 1)::int * (length(d) + 2 - i);
                END LOOP;
                dv := (soma * 10) % 11;
                IF dv = 10 THEN
                  dv := 0;
                END IF;
                d := d || dv::text;
              END LOOP;
              RETURN d;
            END $$
        """))
        assert db.scalar(text("SELECT pg_temp.zz_cpf(0)")) == cpf_ficticio(0, 620_000_000)
        db.execute(text("""
            INSERT INTO bronze.registros (
                sistema_origem, tabela, id_origem, dados, hash, execucao_id
            )
            SELECT 'CORESSO', 'PES_Pessoa', 'zzep-' || i,
                   jsonb_build_object(
                     'pes_id', 'ZZEP-' || i,
                     'pes_nome', 'ZZ EDUCACAO PERF ' || i,
                     'pes_idFiliacaoMae', CASE WHEN i > 0 THEN 'zzep-' || (i - 1) END
                   ),
                   md5('pes' || i::text), :ex
              FROM generate_series(0, :ultimo) s(i)
        """), {"ex": ex.id, "ultimo": N_PESSOAS - 1})
        db.execute(text("""
            INSERT INTO bronze.registros (
                sistema_origem, tabela, id_origem, dados, hash, execucao_id
            )
            SELECT 'CORESSO', 'PES_PessoaDocumento', 'zzed-' || i,
                   jsonb_build_object(
                     'pes_id', 'zzep-' || i,
                     'tdo_classe', 1,
                     'psd_numero', pg_temp.zz_cpf(i)
                   ),
                   md5('doc' || i::text), :ex
              FROM generate_series(0, :ultimo) s(i)
        """), {"ex": ex.id, "ultimo": N_DOCS - 1})
        db.execute(text("""
            INSERT INTO silver.cidadaos (cidadao_id, nome)
            SELECT 'zzedperf-' || i, 'ZZ EDUCACAO PERF ' || i
              FROM generate_series(0, :ultimo) s(i)
        """), {"ultimo": N_DOCS - 1})
        db.execute(text("""
            INSERT INTO silver.identificadores (cidadao_id, tipo, valor)
            SELECT 'zzedperf-' || i, 'cpf', pg_temp.zz_cpf(i)
              FROM generate_series(0, :ultimo) s(i)
        """), {"ultimo": N_DOCS - 1})
        with caplog.at_level(logging.INFO, logger="app.genealogia.materializar"):
            _fortes(db, 1)
        db.execute(text("SET LOCAL enable_nestloop = off"))
        _sem_nested_loop_no_pes_id(_plano(db, SQL_ARESTA_FILIACAO))
        amostra = cpf_ficticio(0, 620_000_000)
        assert amostra not in caplog.text
        linha = next(r for r in caplog.messages if "passo=forte_educacao_filiacao" in r)
        segundos = float(linha.split("segundos=")[1])
        assert segundos < 30, linha
        n = db.scalar(text("""
            SELECT count(*) FROM gold.genealogia_arestas
             WHERE base = 'EDUCACAO' AND criterio = 'pes_idFiliacaoMae' AND origem LIKE 'zzedperf-%'
        """))
        assert n == N_DOCS - 1
    finally:
        db.rollback()

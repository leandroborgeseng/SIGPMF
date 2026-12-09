"""Teste da proteção SAVEPOINT na migração 0058 (índice GIN pg_trgm)."""
from pathlib import Path


def test_migracao_0058_tem_savepoint_trgm():
    """Migração 0058 usa SAVEPOINT para tolerar pg_trgm indisponível, igual à 0052."""
    raiz = Path(__file__).resolve().parents[1]
    texto = (raiz / "alembic" / "versions" / "0058_indice_gin_nome_cidadao.py").read_text(encoding="utf-8")
    
    # Verifica que usa SAVEPOINT (proteção)
    assert "SAVEPOINT sigpmf_trgm" in texto
    assert "ROLLBACK TO SAVEPOINT" in texto
    assert "RELEASE SAVEPOINT" in texto
    
    # Verifica que tem a função _trgm_disponivel
    assert "def _trgm_disponivel()" in texto
    
    # Verifica que o upgrade usa a função (não cria índice se trgm não disponível)
    assert "if _trgm_disponivel():" in texto
    
    # Verifica que CREATE INDEX está condicional
    assert "CREATE INDEX IF NOT EXISTS idx_cidadao_sistemas_nome_gin" in texto
    
    # Verifica que downgrade tem IF EXISTS
    assert "DROP INDEX IF EXISTS gold.idx_cidadao_sistemas_nome_gin" in texto
    
    # Verifica que docstring menciona 0052, não 0002
    assert "0052" in texto
    assert "A extensão pg_trgm já existe desde a migração 0052" in texto


def test_migracao_0058_idempotente():
    """Migração 0058 usa IF NOT EXISTS em CREATE INDEX e IF EXISTS em DROP INDEX."""
    raiz = Path(__file__).resolve().parents[1]
    texto = (raiz / "alembic" / "versions" / "0058_indice_gin_nome_cidadao.py").read_text(encoding="utf-8")
    
    # Garantias de idempotência
    assert "CREATE EXTENSION IF NOT EXISTS pg_trgm" in texto
    assert "CREATE INDEX IF NOT EXISTS" in texto
    assert "DROP INDEX IF EXISTS" in texto
    
    # Não tem DROP EXTENSION (mantém extensão no downgrade)
    assert "DROP EXTENSION" not in texto.upper()

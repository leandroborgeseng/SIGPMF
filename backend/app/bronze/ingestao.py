"""Ingestão bronze: JSONB bruto + origem + hash + execução. Idempotente por (origem, id, hash).
Cada lote é confirmado (commit) separadamente: se a carga falhar, a próxima retoma sem duplicar."""
import hashlib
import json
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.camadas import RegistroBronze
from app.models.controle import Log


def hash_registro(dados: dict[str, Any]) -> str:
    canon = json.dumps(dados, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(canon.encode()).hexdigest()


def data_movimentacao_id(valor: Any) -> str:
    """Instante da conta corrente no id, sempre `AAAA-MM-DDTHH:MM:SS.ffffff`.

    Datetime, date e texto ISO (com espaço ou `T`) do mesmo instante produzem o mesmo texto.
    Sem fuso: o relógio da origem entra como veio. Valor ilegível permanece o texto, sem inventar data.
    """
    if valor in (None, ""):
        return ""
    dt: datetime | None
    if isinstance(valor, datetime):
        dt = valor
    elif isinstance(valor, date):
        dt = datetime(valor.year, valor.month, valor.day)
    else:
        try:
            dt = datetime.fromisoformat(str(valor).strip().replace("Z", "+00:00"))
        except ValueError:
            return str(valor).strip()
    if dt.tzinfo is not None:
        dt = dt.replace(tzinfo=None)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f")


# Colunas int da PK da conta corrente. SEQU e CODI são varchar e não passam por aqui.
# Sequencia é a mesma suposição de TIPOS_PK_CC: int, ainda não confirmada na origem.
_COLUNAS_INTEIRAS_ID = frozenset({"ANO", "Sequencia"})


def inteiro_id(valor: Any) -> str:
    """Inteiro da PK sem casa decimal: 1, 1.0, Decimal('1.00') e '1' viram '1'."""
    if valor is None or valor == "":
        return ""
    if isinstance(valor, bool):
        raise ValueError("Identidade inteira não aceita bool.")
    if isinstance(valor, int):
        return str(valor)
    if isinstance(valor, float):
        if not valor.is_integer():
            return str(valor)
        return str(int(valor))
    if isinstance(valor, Decimal):
        numero = valor
    else:
        texto = str(valor).strip()
        try:
            numero = Decimal(texto)
        except InvalidOperation:
            return texto
    if numero != numero.to_integral_value():
        return format(numero, "f")
    return str(int(numero))


def _parte_id(coluna: str, valor: Any) -> str:
    if coluna == "Data_Movimentacao":
        return data_movimentacao_id(valor)
    if coluna in _COLUNAS_INTEIRAS_ID:
        return inteiro_id(valor)
    return "" if valor is None else str(valor)


def _id(chave: str | tuple, r: dict) -> str:
    if isinstance(chave, tuple):
        return "|".join(_parte_id(c, r.get(c)) for c in chave)
    return str(r[chave])


def _data(v: Any) -> datetime | None:
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v))
    except ValueError:
        return None


def ambiente_da_origem(sistema: str) -> str:
    """SIL: o ambiente da base realmente usada (SIL_USAR_SANDBOX); SEI: homologação -> 'sandbox'; demais: 'producao'."""
    if sistema == "SEI":
        from app.connectors.sei.config import HOMOLOGACAO, ConfigSei
        return "sandbox" if ConfigSei.do_ambiente().ambiente == HOMOLOGACAO else "producao"
    if sistema == "EDDYDATA":
        from app.connectors.eddydata.config import ConfigEddydata
        return ConfigEddydata.do_ambiente().subdominio_ativo or "producao"
    if sistema != "SIL":
        return "producao"
    from app.connectors.sil.config import ConfigSil
    return ConfigSil.do_ambiente().ambiente or "producao"


def ingere(db: Session, sistema: str, tabela: str, chave: str | tuple, campo_data: str | None,
           registros: list[dict[str, Any]], execucao_id: int, lote: int = 500,
           antes_do_lote: Callable[[int], None] | None = None, rowversion: str | None = None,
           confirmar: bool = True) -> dict[str, int]:
    """Carga completa com hash por linha (S2/CM3); se a origem tiver rowversion, ela substitui o hash."""
    amb = ambiente_da_origem(sistema)
    c = {"lidos": len(registros), "novos": 0, "atualizados": 0, "ignorados": 0, "lotes": 0}
    for n, i in enumerate(range(0, len(registros), lote), start=1):
        if antes_do_lote:
            antes_do_lote(n)
        linhas: dict[tuple[str, str], dict] = {}
        for r in registros[i:i + lote]:
            d = r.get(campo_data) if campo_data else None
            rv = r.get(rowversion) if rowversion else None
            h = hashlib.sha256(f"rowversion:{rv}".encode()).hexdigest() if rv is not None else hash_registro(r)
            if amb != "producao":  # linha de homologação nunca colide com a mesma linha vinda da produção
                h = hashlib.sha256(f"{amb}:{h}".encode()).hexdigest()
            linhas[(_id(chave, r), h)] = {
                "sistema_origem": sistema, "tabela": tabela, "id_origem": _id(chave, r), "dados": r, "hash": h,
                "execucao_id": execucao_id, "atualizado_origem_em": _data(d),
                "ambiente_origem": amb}
        ids = [k[0] for k in linhas]
        existentes = set(db.scalars(select(RegistroBronze.id_origem).where(
            RegistroBronze.sistema_origem == sistema, RegistroBronze.tabela == tabela,
            RegistroBronze.id_origem.in_(ids), RegistroBronze.ambiente_origem == amb)))  # LOW: por ambiente
        stmt = insert(RegistroBronze).values(list(linhas.values())).on_conflict_do_nothing(
            index_elements=["sistema_origem", "tabela", "id_origem", "hash"]).returning(RegistroBronze.id_origem)
        inseridos = [row[0] for row in db.execute(stmt)]
        atual = sum(1 for x in inseridos if x in existentes)
        c["atualizados"] += atual
        c["novos"] += len(inseridos) - atual
        c["ignorados"] += len(registros[i:i + lote]) - len(inseridos)
        c["lotes"] += 1
        db.add(Log(execucao_id=execucao_id, nivel="INFO",
                   mensagem=f"{sistema}.{tabela} lote {n}: lidos={len(registros[i:i + lote])} gravados={len(inseridos)}"))
        if confirmar:
            db.commit()  # lote confirmado
        else:
            db.flush()  # amostra por conector: a transação inteira é confirmada pelo chamador
    return c

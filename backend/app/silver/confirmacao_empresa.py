"""Ligação cidadão–empresa confirmada por um admin.

Chama `liga_cidadao_empresa`. Desfazer só baixa a flag `ativo`: a linha e a
auditoria ficam. O CNPJ completo não entra em log; a auditoria fica na rota.
"""
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.identity.documento import classifica_cnpj
from app.models.camadas import Cidadao, Identificador
from app.models.prata_modelo import CidadaoEmpresa, Empresa
from app.silver.modelo import (
    ChaveHashSemSegredo,
    CpfInvalidoParaLigacao,
    cpf_apto_para_ligacao,
    liga_cidadao_empresa,
)

PAPEL = "titular"
SISTEMA = "confirmacao_admin"
TABELA = "admin"


def cnpj_confirmavel(valor: str | None) -> str:
    """14 posições com dígitos verificadores. A mensagem não devolve o valor informado."""
    classe = classifica_cnpj(valor)
    if not classe.valor:
        raise HTTPException(400, "CNPJ inválido.")
    return classe.valor


def _cidadao(db: Session, cidadao_id: str) -> Cidadao:
    cid = db.get(Cidadao, cidadao_id)
    if cid is None:
        raise HTTPException(404, "Cidadão não encontrado")
    return cid


def _cpf(db: Session, cidadao_id: str) -> str:
    valores = db.scalars(select(Identificador.valor).where(
        Identificador.cidadao_id == cidadao_id, Identificador.tipo == "cpf"))
    for valor in valores:
        if cpf_apto_para_ligacao(valor):
            return str(valor)
    raise HTTPException(422, "O cidadão não tem CPF válido para ligar a empresa.")


def _empresa(db: Session, cnpj: str) -> Empresa:
    achada = db.scalar(select(Empresa).where(Empresa.cnpj == cnpj))
    if achada is not None:
        return achada
    nova = Empresa(cnpj=cnpj, fonte_inscricao=SISTEMA, inscricao_municipal=cnpj)
    try:
        with db.begin_nested():
            db.add(nova)
            db.flush()
    except IntegrityError:
        achada = db.scalar(select(Empresa).where(Empresa.cnpj == cnpj))
        if achada is None:
            raise
        return achada
    return nova


def confirmar(db: Session, *, cidadao_id: str, cnpj: str) -> tuple[CidadaoEmpresa, str]:
    """Liga e reativa. Devolve a linha e o CNPJ só com dígitos, para a auditoria da rota."""
    documento = cnpj_confirmavel(cnpj)
    _cidadao(db, cidadao_id)
    cpf = _cpf(db, cidadao_id)
    empresa = _empresa(db, documento)
    try:
        lig = liga_cidadao_empresa(
            db, cidadao_id=cidadao_id, empresa_id=empresa.id, cpf=cpf,
            papel=PAPEL, sistema=SISTEMA, tabela=TABELA)
    except CpfInvalidoParaLigacao:
        raise HTTPException(422, "O cidadão não tem CPF válido para ligar a empresa.") from None
    except ChaveHashSemSegredo:
        raise HTTPException(503, "A ligação de empresa não está disponível neste ambiente.") from None
    lig.ativo = True
    lig.removido_em = None
    lig.removido_por = None
    lig.motivo_remocao = None
    db.flush()
    return lig, documento


def desfazer(db: Session, *, cidadao_id: str, cnpj: str, usuario: str, motivo: str) -> tuple[CidadaoEmpresa, str]:
    """Baixa `ativo`. Não apaga a linha nem a auditoria."""
    documento = cnpj_confirmavel(cnpj)
    _cidadao(db, cidadao_id)
    empresa = db.scalar(select(Empresa).where(Empresa.cnpj == documento))
    lig = None
    if empresa is not None:
        lig = db.scalar(select(CidadaoEmpresa).where(
            CidadaoEmpresa.cidadao_id == cidadao_id,
            CidadaoEmpresa.empresa_id == empresa.id,
            CidadaoEmpresa.papel == PAPEL,
            CidadaoEmpresa.ativo.is_(True)))
    if lig is None:
        raise HTTPException(404, "Não há vínculo ativo com este CNPJ.")
    lig.ativo = False
    lig.removido_em = datetime.now(UTC)
    lig.removido_por = (usuario or "")[:200]
    lig.motivo_remocao = motivo.strip()[:300]
    db.flush()
    return lig, documento

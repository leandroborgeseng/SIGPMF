"""Rotas do shell de painéis. Escopo do secretário checado AQUI, no backend (P08), sempre (não depende do front)."""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.core.audit import audita
from app.core.db import get_db
from app.core.security import usuario_atual
from app.models.controle import Usuario
from app.paineis import servico
from app.paineis.prazos import montar_prazos, nome_na_folha
from app.paineis.privacidade import k_do_cubo
from app.plano_governo.modelo import PlanoGovernoEstado
from app.services.acesso_secretaria import TODAS, secretarias_vigentes

paineis = APIRouter(prefix="/paineis", tags=["paineis"])
PERFIS_TUDO = ("admin",)  # TI administra a plataforma; prefeito = vínculo TODAS


def escopo_do_usuario(db: Session, u: Usuario) -> frozenset[str] | None:
    """None = vê todas as secretarias (prefeito/TI). Conjunto = só as secretarias com vínculo vigente."""
    if u.perfil in PERFIS_TUDO:
        return None
    sec = secretarias_vigentes(db, u)
    if TODAS in sec:
        return None
    return frozenset(sec)


@paineis.get("")
def lista(u: Usuario = Depends(usuario_atual)):
    return [{"chave": p.chave, "titulo": p.titulo, "exemplo": p.exemplo} for p in servico.PAINEIS.values()]


@paineis.get("/prazos")
def prazos(req: Request, secretaria: str | None = None, u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Prazos com data no plano. Escopo = `escopo_do_usuario` (a mesma regra do painel; não é outra permissão)."""
    esc = escopo_do_usuario(db, u)
    if esc is not None and not esc:
        audita(db, u.email, "painel_negado", "prazos", {"razao": "sem_vinculo_vigente"}, req.client.host if req.client else None)
        raise HTTPException(403, "Sem vínculo vigente com uma secretaria.")
    secretaria = (secretaria or "").strip()[:80] or None
    if esc is not None and secretaria and secretaria not in esc:
        audita(db, u.email, "painel_negado", "prazos", {"razao": "outra_secretaria"}, req.client.host if req.client else None)
        raise HTTPException(403, "Sem acesso a dados desta secretaria")
    if esc is not None and len(esc) == 1:
        secretaria = next(iter(esc))
    nomes = servico.nomes_secretarias(db)
    codigos = sorted(nomes) if esc is None else sorted(esc)
    k = k_do_cubo("saude" if secretaria == "SAUDE" else "pessoas")
    registro = db.get(PlanoGovernoEstado, 1)
    corpo = montar_prazos(registro.conteudo if registro else None, secretaria, k)
    return {**corpo, "k": k, "secretaria": secretaria,
            "secretaria_nome": nomes.get(secretaria, secretaria) if secretaria else None,
            "nome_painel": nome_na_folha(secretaria), "escopo_unico": esc is not None and len(esc) == 1,
            "secretarias": [{"codigo": c, "nome": nomes.get(c, c)} for c in codigos if c != TODAS]}


@paineis.get("/{chave}")
def painel(chave: str, req: Request, competencia: str | None = None, secretaria: str | None = None,
           caminho: list[str] = Query(default=[]), u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Só agregados do ouro. Sem vínculo vigente (e sem ser prefeito/TI) = 403; outra secretaria = 403 auditado."""
    esc = escopo_do_usuario(db, u)
    if esc is not None and not esc:
        audita(db, u.email, "painel_negado", chave, {"razao": "sem_vinculo_vigente"}, req.client.host if req.client else None)
        raise HTTPException(403, "Sem vínculo vigente com uma secretaria.")
    try:
        return servico.painel(db, chave, competencia=competencia, secretaria=secretaria, caminho=caminho[:3], escopo=esc)
    except servico.AcessoNegado:
        audita(db, u.email, "painel_negado", chave, {"razao": "outra_secretaria"}, req.client.host if req.client else None)
        raise HTTPException(403, "Sem acesso a dados desta secretaria") from None
    except servico.PedidoInvalido as e:
        raise HTTPException(400, str(e)) from None

"""Tela do administrativo Eddydata. Não chama a API de origem."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.connectors.eddydata.config import ConfigEddydata
from app.connectors.eddydata.recursos import COLUNAS_ESPERADAS, RECURSOS_V1
from app.core.db import get_db
from app.core.security import ADMIN, usuario_atual
from app.models.controle import Agendamento, Usuario
from app.models.eddydata import EddyDeparaUnidade, EddyUnidade
from app.services.painel_eddydata import painel

eddydata = APIRouter(tags=["eddydata"])
_OBS_AGENDA = "06:10 fica fora da janela padrão, que termina às 06:00."


@eddydata.get("/conectores/eddydata/status")
def status(u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    cfg = ConfigEddydata.do_ambiente()
    ag = db.scalar(select(Agendamento).where(Agendamento.conector == "eddydata"))
    unidades = [{"id_origem": x.id_origem, "nome": x.nome}
                for x in db.scalars(select(EddyUnidade).order_by(EddyUnidade.nome).limit(200))]
    return {
        **cfg.resumo_publico(),
        "recursos": list(RECURSOS_V1),
        "colunas_esperadas": {k: list(v) for k, v in COLUNAS_ESPERADAS.items()},
        "agenda": None if ag is None else {"horario": ag.horario, "ativo": bool(ag.ativo), "observacao": _OBS_AGENDA},
        "unidades": unidades,
    }


class DeparaIn(BaseModel):
    unidade_id_origem: str = Field(min_length=1, max_length=40)
    secretaria: str = Field(min_length=1, max_length=200)


@eddydata.put("/conectores/eddydata/depara")
def depara(dados: DeparaIn, u: Usuario = Depends(ADMIN), db: Session = Depends(get_db)):
    origem = dados.unidade_id_origem.strip()
    nome = dados.secretaria.strip()
    if not origem or not nome:
        raise HTTPException(422, "Informe a unidade e a secretaria.")
    row = db.scalar(select(EddyDeparaUnidade).where(EddyDeparaUnidade.unidade_id_origem == origem))
    if row is None:
        db.add(EddyDeparaUnidade(unidade_id_origem=origem, secretaria=nome))
    else:
        row.secretaria = nome
    db.commit()
    return {"ok": True}


@eddydata.get("/painel/eddydata")
def ver_painel(u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    from app.paineis.rotas import escopo_do_usuario
    esc = escopo_do_usuario(db, u)
    if esc is not None and not esc:
        raise HTTPException(403, "Sem vínculo vigente com uma secretaria.")
    cfg = ConfigEddydata.do_ambiente()
    corpo = painel(db, ambiente=cfg.subdominio_ativo)
    if esc is not None:
        corpo["por_secretaria"] = [x for x in corpo["por_secretaria"] if x["secretaria"] in esc]
        corpo["vazio"] = not any((corpo["por_secretaria"], corpo["contratos"], corpo["emendas"], corpo["convenios"]))
    return corpo

"""Limite de falhas do POST /auth/login, por usuário e por IP (mesmo padrão do portal do cidadão).

Persistido em controle.portal_acessos (tipo ``limite_login``, sem migração), então vale entre processos e reinícios.
A chave é um HMAC do identificador (usuário ou IP): nem o login digitado nem o IP ficam em claro nessa tabela.
Só falha de credencial conta. Enquanto o contador está no teto, a resposta é 429 com Retry-After mesmo para a senha
certa (senão o bloqueio não impediria a adivinhação). Login correto zera o contador do usuário, não o do IP.
O bloqueio por usuário vale para qualquer origem: quem erra a senha de alguém pode travar a conta por uma janela; o
bloqueio por IP vale por endereço real (uvicorn --proxy-headers com FORWARDED_ALLOW_IPS restrito à rede interna).
"""
import hashlib
import hmac
import math
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, Request
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.audit import audita
from app.core.config import get_settings
from app.portal_cidadao.modelos import AcessoCidadao

TIPO = "limite_login"


def _agora() -> datetime:
    return datetime.now(UTC)


def _utc(d: datetime) -> datetime:
    return d.replace(tzinfo=UTC) if d.tzinfo is None else d


def _chave(tipo: str, valor: str) -> str:
    return hmac.new(get_settings().jwt_secret.encode(), f"login:{tipo}:{valor}".encode(), hashlib.sha256).hexdigest()


def _chaves(req: Request, login: str) -> list[tuple[str, str, int]]:
    s = get_settings()
    ip = req.client.host if req.client else "desconhecido"
    return [("usuario", login[:200], s.login_max_falhas_usuario), ("ip", ip, s.login_max_falhas_ip)]


def _retry_after(db: Session, req: Request, login: str) -> int | None:
    """Segundos até liberar, se algum contador ativo já chegou ao teto; senão None."""
    agora = _agora()
    espera = None
    for tipo, valor, teto in _chaves(req, login):
        r = db.get(AcessoCidadao, _chave(tipo, valor))
        if r is None or r.tipo != TIPO or _utc(r.expira_em) <= agora or r.tentativas < teto:
            continue
        seg = max(1, math.ceil((_utc(r.expira_em) - agora).total_seconds()))
        espera = max(espera or 0, seg)
    return espera


def exige_liberado(db: Session, req: Request, login: str) -> None:
    """429 + Retry-After se o usuário ou o IP está no teto de falhas. Não grava nada."""
    seg = _retry_after(db, req, login)
    if seg is not None:
        raise HTTPException(429, f"Muitas tentativas de login. Tente novamente em {math.ceil(seg / 60)} min.",
                            headers={"Retry-After": str(seg)})


def registra_falha(db: Session, req: Request, login: str) -> None:
    """Conta a falha no usuário e no IP (janela nova se a anterior expirou). Quem cruza o teto é auditado uma vez."""
    agora = _agora()
    db.execute(delete(AcessoCidadao).where(AcessoCidadao.tipo == TIPO, AcessoCidadao.expira_em < agora - timedelta(days=1))
               .execution_options(synchronize_session=False))
    janela = timedelta(minutes=get_settings().login_janela_min)
    cruzou = []
    for tipo, valor, teto in _chaves(req, login):
        chave = _chave(tipo, valor)
        db.execute(pg_insert(AcessoCidadao).values(chave=chave, tipo=TIPO, tentativas=0, expira_em=agora + janela)
                   .on_conflict_do_nothing(index_elements=["chave"]))
        r = db.scalar(select(AcessoCidadao).where(AcessoCidadao.chave == chave).with_for_update())
        if _utc(r.expira_em) <= agora:
            r.tentativas = 0
            r.expira_em = agora + janela
        r.tentativas += 1
        if r.tentativas == teto:
            cruzou.append(tipo)
    db.commit()
    for tipo in cruzou:  # sem o login digitado: só o tipo de bloqueio e o IP
        audita(db, None, "login_bloqueado", "auth", {"por": tipo}, req.client.host if req.client else None)


def zera_usuario(db: Session, login: str) -> None:
    """Login correto: o contador do usuário recomeça. O do IP segue correndo."""
    db.execute(delete(AcessoCidadao).where(AcessoCidadao.chave == _chave("usuario", login[:200]), AcessoCidadao.tipo == TIPO)
               .execution_options(synchronize_session=False))
    db.commit()

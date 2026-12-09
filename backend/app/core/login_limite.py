"""Limite de falhas do POST /auth/login, por usuário e (quando o IP é público) por IP.

Persistido em controle.portal_acessos (tipo ``limite_login``, sem migração), então vale entre processos e reinícios.
A chave é um HMAC do identificador inteiro (usuário ou IP), sem truncar: nem o login digitado nem o IP ficam em claro.
Só falha de credencial fica no contador. A vaga é reservada (incremento atômico com ``SELECT … FOR UPDATE``) **antes**
de validar a senha; no sucesso a vaga do usuário é zerada e a do IP, se houver, é desfeita. Enquanto o contador está
no teto, a resposta é 429 com Retry-After mesmo para a senha certa (senão o bloqueio não impediria a adivinhação).

O bloqueio por usuário vale para qualquer origem: quem erra a senha de alguém pode travar a conta por uma janela.
O limite por IP só vale quando ``request.client.host`` é um endereço público (o IP real, depois do
``uvicorn --proxy-headers``). Se o IP visto for o de um proxy ou estiver nas faixas de ``FORWARDED_ALLOW_IPS``
(redes privadas/loopback), ou se o IP real não chegar, o limite por IP é ignorado: vale só o do usuário, e um
WARNING é registrado uma vez no processo (evita que o IP do nginx trave o login de todo mundo).
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import math
import os
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, Request
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.audit import audita
from app.core.config import get_settings
from app.portal_cidadao.modelos import AcessoCidadao

TIPO = "limite_login"
# Mesmo padrão do compose (FORWARDED_ALLOW_IPS) quando a variável não está definida.
REDES_PROXY_PADRAO = "127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"

_log = logging.getLogger("sigpmf.login")
_aviso_ip_lock = threading.Lock()
_aviso_ip_emitido = False


def reset_aviso_ip() -> None:
    """Só para testes: o WARNING de IP ignorado volta a poder ser emitido."""
    global _aviso_ip_emitido
    with _aviso_ip_lock:
        _aviso_ip_emitido = False


def _agora() -> datetime:
    return datetime.now(UTC)


def _utc(d: datetime) -> datetime:
    return d.replace(tzinfo=UTC) if d.tzinfo is None else d


def _chave(tipo: str, valor: str) -> str:
    return hmac.new(get_settings().jwt_secret.encode(), f"login:{tipo}:{valor}".encode(), hashlib.sha256).hexdigest()


def _redes_proxy() -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    bruto = (os.environ.get("FORWARDED_ALLOW_IPS") or "").strip() or REDES_PROXY_PADRAO
    redes: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for parte in bruto.split(","):
        parte = parte.strip()
        if not parte or parte == "*":
            continue
        try:
            redes.append(ipaddress.ip_network(parte, strict=False))
        except ValueError:
            continue
    if not redes:
        redes = [ipaddress.ip_network(p, strict=False) for p in REDES_PROXY_PADRAO.split(",")]
    return redes


def _ip_publico(ip: str | None) -> bool:
    """True só quando o endereço é um IP público (não loopback, não faixa de proxy/rede privada)."""
    if not ip:
        return False
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return not any(addr in rede for rede in _redes_proxy())


def _avisa_ip_ignorado() -> None:
    global _aviso_ip_emitido
    with _aviso_ip_lock:
        if _aviso_ip_emitido:
            return
        _aviso_ip_emitido = True
    _log.warning(
        "Limite de login por IP desligado: o endereço visto é de proxy ou rede privada, ou o IP real não chegou. "
        "Vale só o limite por usuário."
    )


def _chaves(req: Request, login: str) -> list[tuple[str, str, int]]:
    s = get_settings()
    pares: list[tuple[str, str, int]] = [("usuario", login, s.login_max_falhas_usuario)]
    ip = req.client.host if req.client else None
    if _ip_publico(ip):
        pares.append(("ip", ip, s.login_max_falhas_ip))
    else:
        _avisa_ip_ignorado()
    return pares


@dataclass
class Reserva:
    """Vagas reservadas nesta tentativa (para desfazer no sucesso e auditar no bloqueio)."""
    itens: list[tuple[str, str, int]] = field(default_factory=list)  # tipo, valor, tentativas após a reserva
    cruzou: list[str] = field(default_factory=list)


def _retry_headers(expira_em: datetime) -> dict[str, str]:
    seg = max(1, math.ceil((_utc(expira_em) - _agora()).total_seconds()))
    return {"Retry-After": str(seg)}


def _bloqueado(expira_em: datetime) -> HTTPException:
    seg = int(_retry_headers(expira_em)["Retry-After"])
    return HTTPException(429, f"Muitas tentativas de login. Tente novamente em {math.ceil(seg / 60)} min.",
                         headers={"Retry-After": str(seg)})


def _garante_linha(db: Session, chave: str, agora: datetime, expira: datetime) -> AcessoCidadao:
    db.execute(pg_insert(AcessoCidadao).values(chave=chave, tipo=TIPO, tentativas=0, expira_em=expira)
               .on_conflict_do_nothing(index_elements=["chave"]))
    r = db.scalar(select(AcessoCidadao).where(AcessoCidadao.chave == chave).with_for_update())
    if r is None:  # defesa: o insert perdeu a corrida e o SELECT não viu? relê
        r = db.scalar(select(AcessoCidadao).where(AcessoCidadao.chave == chave).with_for_update())
    if _utc(r.expira_em) <= agora:
        r.tentativas = 0
        r.expira_em = expira
    return r


def reserva(db: Session, req: Request, login: str) -> Reserva:
    """Reserva uma vaga (incremento com ``FOR UPDATE``) em cada contador aplicável, antes de olhar a senha.

    Se algum já está no teto, desfaz a reserva desta requisição e responde 429 com Retry-After.
    """
    agora = _agora()
    db.execute(delete(AcessoCidadao).where(AcessoCidadao.tipo == TIPO, AcessoCidadao.expira_em < agora - timedelta(days=1))
               .execution_options(synchronize_session=False))
    janela = timedelta(minutes=get_settings().login_janela_min)
    expira = agora + janela
    pares = _chaves(req, login)
    # Ordem estável pela chave HMAC: evite deadlock entre transações (usuário+IP vs IP+usuário).
    pares_ord = sorted(pares, key=lambda p: _chave(p[0], p[1]))
    res = Reserva()
    for tipo, valor, teto in pares_ord:
        r = _garante_linha(db, _chave(tipo, valor), agora, expira)
        if r.tentativas >= teto:
            db.rollback()
            raise _bloqueado(r.expira_em)
        r.tentativas += 1
        res.itens.append((tipo, valor, r.tentativas))
        if r.tentativas == teto:
            res.cruzou.append(tipo)
    db.commit()
    return res


def confirma_falha(db: Session, req: Request, res: Reserva) -> None:
    """A senha (ou o usuário) não conferiu: a vaga já está no contador. Audita o bloqueio uma vez, se cruzou o teto."""
    for tipo in res.cruzou:  # sem o login digitado: só o tipo de bloqueio e o IP
        audita(db, None, "login_bloqueado", "auth", {"por": tipo}, req.client.host if req.client else None)


def confirma_sucesso(db: Session, req: Request, login: str, res: Reserva) -> None:
    """Login correto: zera o contador do usuário e desfaz a vaga reservada no IP (o do IP não conta sucesso)."""
    agora = _agora()
    expira = agora + timedelta(minutes=get_settings().login_janela_min)
    for tipo, valor, _n in res.itens:
        chave = _chave(tipo, valor)
        if tipo == "usuario":
            db.execute(delete(AcessoCidadao).where(AcessoCidadao.chave == chave, AcessoCidadao.tipo == TIPO)
                       .execution_options(synchronize_session=False))
            continue
        r = _garante_linha(db, chave, agora, expira)
        r.tentativas = max(0, r.tentativas - 1)
    db.commit()

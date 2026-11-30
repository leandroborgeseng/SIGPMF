"""Portal em modo somente leitura, autenticado pela sessão do servidor.

Não cria nem reaproveita sessão do cidadão e não emite o cookie franca_cidadao.
A escrita do portal recusa o cabeçalho de visualização com 403.
"""
from datetime import date, datetime
from urllib.parse import unquote
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import audita
from app.core.db import get_db
from app.core.permissoes import PERMISSAO_VISUALIZAR_COMO, tem_permissao
from app.core.security import usuario_atual
from app.identity.cpf import mascara
from app.models.camadas import Cidadao, DadoGold, Identificador, Imovel, ImovelPossuidor, Lancamento
from app.models.controle import Usuario
from app.portal_cidadao import ficha as ficha_portal
from app.silver.faixa_lancamento import filtro_publico

HEADER_VIS = "X-SIGPMF-Visualizar-Como"
HEADER_MOTIVO = "X-SIGPMF-Motivo"
MOTIVO_MIN = 10
MOTIVO_MAX = 300
ACAO_ABERTURA = "portal_visualizar_abertura"
ACAO_TELA = "portal_visualizar_tela"
ACAO_NEGADO = "portal_visualizar_negado"
MSG_ESCRITA = "Nenhuma ação é possível na visualização do servidor."
_SP = ZoneInfo("America/Sao_Paulo")
_AREAS = ("cadastro", "tributario", "saude", "educacao", "cemiterio", "genealogia", "linha-do-tempo", "fontes")

visualizar = APIRouter(prefix="/portal/visualizar", tags=["portal-visualizar-como"])


class AbrirIn(BaseModel):
    motivo: str = Field(min_length=1, max_length=MOTIVO_MAX)


class TelaIn(BaseModel):
    motivo: str = Field(min_length=1, max_length=MOTIVO_MAX)
    tela: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_-]+$")


def agora_sp() -> str:
    return datetime.now(_SP).isoformat(timespec="seconds")


def _ip(req: Request) -> str | None:
    return req.client.host if req.client else None


def motivo_limpo(texto: str) -> str:
    t = " ".join((texto or "").replace("\r", " ").replace("\n", " ").split())
    if len(t) < MOTIVO_MIN or len(t) > MOTIVO_MAX:
        raise HTTPException(400, f"Informe o motivo (mínimo de {MOTIVO_MIN} caracteres).")
    return t


def motivo_cabecalho(req: Request) -> str:
    bruto = req.headers.get(HEADER_MOTIVO, "")
    try:
        texto = unquote(bruto)
    except ValueError:
        texto = bruto
    return motivo_limpo(texto)


def em_visualizacao(req: Request) -> bool:
    return bool(req.headers.get(HEADER_VIS, "").strip())


def recusa_escrita_visualizacao(req: Request) -> None:
    """Chamado no início das rotas de escrita do portal. Não mexe no cookie."""
    if em_visualizacao(req):
        raise HTTPException(403, MSG_ESCRITA)


def resposta_se_escrita_bloqueada(req: Request) -> JSONResponse | None:
    """Qualquer escrita do portal (fora de /portal/visualizar) com o modo ligado."""
    if req.method in ("GET", "HEAD", "OPTIONS"):
        return None
    path = req.url.path
    if not path.startswith("/api/portal/"):
        return None
    if path.startswith("/api/portal/visualizar"):
        return None
    if not em_visualizacao(req):
        return None
    resp = JSONResponse(status_code=403, content={"detail": MSG_ESCRITA})
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _numero(v):
    return None if v is None else float(v)


def conta_publica(db: Session, c: Cidadao, *, modo_teste: bool, csrf: str, expira_em) -> dict:
    """O mesmo recorte de GET /portal/me. O CPF sai mascarado."""
    cpf = db.scalar(select(Identificador.valor).where(
        Identificador.cidadao_id == c.cidadao_id, Identificador.tipo == "cpf"))
    dados = list(db.scalars(select(DadoGold).where(
        DadoGold.cidadao_id == c.cidadao_id, DadoGold.mais_recente.is_(True),
        DadoGold.campo.in_(["endereco", "email", "telefone"]))))
    posses = list(db.scalars(select(ImovelPossuidor).where(
        ImovelPossuidor.cidadao_id == c.cidadao_id, ImovelPossuidor.ativo.is_(True))))
    imoveis = list(db.scalars(select(Imovel).where(Imovel.codi.in_([p.codi for p in posses])))) if posses else []
    lancs = list(db.scalars(select(Lancamento).where(
        Lancamento.cidadao_id == c.cidadao_id, filtro_publico())
        .order_by(Lancamento.vencimento.desc().nulls_last()).limit(300)))
    hoje = date.today()
    abertos = [x for x in lancs if not x.pago]
    vencidos = [x for x in abertos if x.vencimento and x.vencimento < hoje]
    return {
        "modo_teste": modo_teste,
        "nome": c.nome,
        "cpf": mascara(cpf),
        "nascimento": c.data_nascimento,
        "atualizado_em": c.atualizado_em,
        "cadastro": [{"campo": d.campo, "valor": d.valor, "fonte": d.sistema, "atualizado_em": d.fonte_atualizado_em} for d in dados],
        "imoveis": [{"id": i.codi, "inscricao": i.inscricao, "descricao": i.complemento or "Imóvel cadastrado"} for i in imoveis],
        "lancamentos": [{
            "id": str(x.id), "tributo": x.tributo or "Tributo municipal", "exercicio": x.exercicio,
            "parcela": x.parcela, "imovel": x.codi, "vencimento": x.vencimento, "valor": _numero(x.valor),
            "situacao": "pago" if x.pago else "vencido" if x.vencimento and x.vencimento < hoje else "a_vencer",
        } for x in lancs],
        "totais": {"em_aberto": sum(_numero(x.valor) or 0 for x in abertos), "vencido": sum(_numero(x.valor) or 0 for x in vencidos)},
        "lista_limitada": len(lancs) == 300,
        "csrf": csrf,
        "expira_em": expira_em,
        "aviso_valores": "Valores da última base importada. Juros, descontos e situação atual devem ser confirmados na emissão da guia oficial.",
    }


def _registra(db: Session, u: Usuario, req: Request, acao: str, cid: str, motivo: str | None, tela: str | None) -> None:
    audita(db, u.email, acao, f"cidadao:{cid}", {
        "servidor_id": u.id,
        "servidor_nome": u.nome,
        "cidadao_id": cid,
        "motivo": motivo,
        "tela": tela,
        "em": agora_sp(),
    }, _ip(req))


def _exige(u: Usuario, db: Session, req: Request, cid: str) -> None:
    if tem_permissao(u.perfil, PERMISSAO_VISUALIZAR_COMO):
        return
    _registra(db, u, req, ACAO_NEGADO, cid, None, None)
    raise HTTPException(403, "Perfil sem permissão para ver o portal como o cidadão.")


def _cidadao(db: Session, cid: str) -> Cidadao:
    c = db.get(Cidadao, cid)
    if c is None:
        raise HTTPException(404, "Cidadão não encontrado.")
    return c


def _conta(db: Session, c: Cidadao) -> dict:
    corpo = conta_publica(db, c, modo_teste=False, csrf="", expira_em=None)
    corpo["modo_visualizacao"] = True
    return corpo


def _area(db: Session, area: str, cid: str, limite: int, antes: str | None):
    if area == "cadastro":
        return ficha_portal.cadastro(db, cid)
    if area == "tributario":
        return ficha_portal.tributario(db, cid)
    if area == "saude":
        return ficha_portal.saude(db, cid)
    if area == "educacao":
        return ficha_portal.educacao(db, cid)
    if area == "cemiterio":
        return ficha_portal.cemiterio(db, cid)
    if area == "genealogia":
        return ficha_portal.genealogia(db, cid)
    if area == "fontes":
        return ficha_portal.fontes(db)
    if area == "linha-do-tempo":
        try:
            return ficha_portal.linha(db, cid, limite, antes)
        except ValueError:
            raise HTTPException(422, "antes deve ser AAAA-MM-DD") from None
    raise HTTPException(404, "Área não encontrada.")


@visualizar.post("/{cidadao_id}")
def abrir(cidadao_id: str, dados: AbrirIn, req: Request, response: Response,
          u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    _exige(u, db, req, cidadao_id)
    motivo = motivo_limpo(dados.motivo)
    c = _cidadao(db, cidadao_id)
    _registra(db, u, req, ACAO_ABERTURA, c.cidadao_id, motivo, None)
    response.headers["Cache-Control"] = "no-store"
    return _conta(db, c)


@visualizar.post("/{cidadao_id}/telas")
def registrar_tela(cidadao_id: str, dados: TelaIn, req: Request, response: Response,
                   u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    _exige(u, db, req, cidadao_id)
    motivo = motivo_limpo(dados.motivo)
    c = _cidadao(db, cidadao_id)
    _registra(db, u, req, ACAO_TELA, c.cidadao_id, motivo, dados.tela)
    response.headers["Cache-Control"] = "no-store"
    return {"ok": True, "tela": dados.tela}


@visualizar.get("/{cidadao_id}/acordos")
def acordos(cidadao_id: str, req: Request, response: Response,
            u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Leitura dos acordos. A emissão de guia continua bloqueada."""
    from app.portal_cidadao.rotas import AcordosOut, integracao
    _exige(u, db, req, cidadao_id)
    motivo = motivo_cabecalho(req)
    c = _cidadao(db, cidadao_id)
    resposta = integracao(db, c.cidadao_id, "acordos")
    if not isinstance(resposta, dict) or not isinstance(resposta.get("acordos"), list):
        raise HTTPException(502, "A consulta de acordos está temporariamente indisponível.")
    try:
        corpo = AcordosOut.model_validate(resposta).model_dump(mode="json")
    except ValidationError:
        raise HTTPException(502, "A consulta de acordos está temporariamente indisponível.") from None
    _registra(db, u, req, ACAO_TELA, c.cidadao_id, motivo, "acordos")
    response.headers["Cache-Control"] = "no-store"
    return corpo


@visualizar.get("/{cidadao_id}/{area}")
def area(cidadao_id: str, area: str, req: Request, response: Response, limite: int = 50, antes: str | None = None,
         u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    if area not in _AREAS:
        raise HTTPException(404, "Área não encontrada.")
    _exige(u, db, req, cidadao_id)
    motivo = motivo_cabecalho(req)
    c = _cidadao(db, cidadao_id)
    corpo = _area(db, area, c.cidadao_id, limite, antes)
    _registra(db, u, req, ACAO_TELA, c.cidadao_id, motivo, area)
    response.headers["Cache-Control"] = "no-store"
    return corpo

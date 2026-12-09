import logging
import re
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.schemas import (
    AgendaIn,
    CargaIn,
    ConfirmaObitoIn,
    EmpresaVinculoIn,
    ExecutarBaseIn,
    InterromperIn,
    LoginIn,
    RevelarIn,
    SistemaIn,
    TabelaIn,
    UsuarioIn,
)
from app.connectors.sqlserver.connector import ConfigSqlServer, SqlServerConnector
from app.connectors.sqlserver.politicas import TabelaRecusada, politica
from app.core import login_limite
from app.core.audit import audita
from app.core.config import VERSION, _commit_sha, get_settings
from app.core.db import get_db
from app.core.permissoes import permissoes_de
from app.core.security import ADMIN, CARGA, confere_senha, cria_token, hash_senha, usuario_atual
from app.explorador.servico import QUAR_OCULTA
from app.gold import visao
from app.gold.visao import CAMPOS_DATA
from app.identity.cpf import mascara, normaliza
from app.identity.documento import mascara as mascara_documento
from app.identity.sexo import dado_com_rotulo
from app.models.camadas import (
    Cidadao,
    CidadaoSistemas,
    CorrelacaoPendente,
    DadoGold,
    Endereco,
    Identificador,
    Inconsistencia,
    Lancamento,
    Municipe,
    MunicipePendencia,
    RegistroBronze,
    Vinculo,
)
from app.models.controle import Auditoria, BaseCatalogo, ConfirmacaoObito, Execucao, Log, Sistema, TabelaCatalogo, Usuario
from app.services import acesso_secretaria as acs
from app.services import agenda as ag
from app.services import carga_completa as ccomp
from app.services import carga_conector as cc
from app.services.indicadores import TIPOS_AMOSTRA, bloqueio, indicadores, totais, ultima_execucao
from app.services.pipeline import executar_demo
from app.silver import processamento
from app.util.datas import normaliza_data_iso

publico = APIRouter()
api = APIRouter(dependencies=[Depends(usuario_atual)])


def _ip(req: Request) -> str | None:
    return req.client.host if req.client else None


def _dominios_cid(db: Session, cid: str) -> list[str]:
    """Domínios do cidadão no ouro (para achar a secretaria DONA). Cidadão inexistente = [] (403 antes do 404)."""
    c = db.get(CidadaoSistemas, cid)
    return list(c.dominios or []) if c else []


dom = acs.dom


_AREA_DOMINIO = {"impostos": "tributario"}  # área da linha do tempo -> domínio do ouro


def _naturezas_divida(db: Session, codigos: set[int]) -> dict[int, str]:
    """Nome da natureza (ref.divida_natureza, CSV do DBA); sem a tabela carregada fica só o código."""
    if not codigos:
        return {}
    from sqlalchemy import bindparam
    q = text("SELECT codigo, descricao FROM ref.divida_natureza WHERE codigo IN :c").bindparams(bindparam("c", expanding=True))
    return {c: d for c, d in db.execute(q, {"c": sorted(codigos)}).all()}


def _origem_divida(natureza_nome: str | None, imovel: str | None) -> str | None:
    """Origem legível: natureza (ref.divida_natureza) + imóvel quando houver; nunca supõe IPTU."""
    if natureza_nome and imovel:
        return f"{natureza_nome} — imóvel {imovel}"
    if imovel:
        return f"Imóvel {imovel}"
    return natureza_nome or None


def _menor_cid(db: Session, cid: str) -> bool:
    """R4: o cidadão é menor (ou sem nascimento: trata como menor). Só lê quando a regra está ligada."""
    if not acs.rbac_ativo():
        return False
    c = db.get(Cidadao, cid)
    return _menor(c.data_nascimento if c else None)


_log_health = logging.getLogger(__name__)


@publico.get("/health")
def health(db: Session = Depends(get_db)):
    try:
        db.execute(text("select 1"))
    except Exception:  # noqa: BLE001
        return JSONResponse(status_code=503, content={"status": "erro", "db": "down", "versao": VERSION, "migracao": None, "commit": _commit_sha()})
    return {"status": "ok", "db": "ok", "versao": VERSION, "migracao": _migracao(db), "commit": _commit_sha()}


def _migracao(db: Session) -> str | None:
    """version_num do alembic (só o id da revisão, sem dado sensível). Falha -> None; nunca derruba o health."""
    try:
        with db.begin_nested():
            v = db.execute(text("select version_num from controle.alembic_version limit 1")).scalar()
        return str(v) if v is not None else None
    except Exception as exc:  # noqa: BLE001 - só a classe no log, nada na resposta
        _log_health.warning("health: migracao ilegivel (%s)", type(exc).__name__)
        return None


@publico.post("/auth/login")
def login(dados: LoginIn, req: Request, db: Session = Depends(get_db)):
    reserva = login_limite.reserva(db, req, dados.login)  # incrementa com FOR UPDATE; 429 se já no teto
    u = db.scalar(select(Usuario).where(Usuario.email == dados.login, Usuario.ativo.is_(True)))
    if u is None or not confere_senha(dados.senha, u.senha_hash):
        audita(db, dados.login[:200], "login_falha", "auth", ip=_ip(req))
        login_limite.confirma_falha(db, req, reserva)
        raise HTTPException(401, "Usuário ou senha inválidos")
    login_limite.confirma_sucesso(db, req, dados.login, reserva)
    audita(db, u.email, "login", "auth", ip=_ip(req))
    return {"access_token": cria_token(u), "token_type": "bearer", "perfil": u.perfil, "nome": u.nome,
            "permissoes": permissoes_de(u.perfil)}


@api.get("/auth/me")
def me(u: Usuario = Depends(usuario_atual)):
    return {"email": u.email, "nome": u.nome, "perfil": u.perfil, "permissoes": permissoes_de(u.perfil)}


# ---------- Dashboard ----------
def _contagens_dashboard(db: Session) -> dict:
    """Contagens pesadas do dashboard (só SELECT no Postgres), lidas pelo contagens_cache."""
    def n(m):
        return db.scalar(select(func.count()).select_from(m)) or 0
    return {
        "sistemas": n(Sistema), "tabelas": n(TabelaCatalogo),
        # #35: linha SEI reclassificada para restrito não aparece nem na contagem (mesmo filtro dos indicadores)
        "bronze": {"registros": db.scalar(select(func.count()).select_from(RegistroBronze)
                                          .where(RegistroBronze.quarentena.is_distinct_from(QUAR_OCULTA))) or 0},
        "silver": {"cidadaos": n(Cidadao), "vinculos": n(Vinculo), "pendentes": n(CorrelacaoPendente),
                   "inconsistencias": n(Inconsistencia)},
        "gold": {"cidadaos": n(CidadaoSistemas), "dados": n(DadoGold)},
    }


@api.get("/dashboard")
def dashboard(db: Session = Depends(get_db)):
    from app.services import contagens_cache
    contagens, atualizando = contagens_cache.obter(db, "dashboard", _contagens_dashboard)
    # cache frio (sem retrato): devolve 0, mantém compatibilidade com frontend. A thread de fundo já está
    # calculando; recalcular de forma bloqueante na requisição seria o COUNT(*) pesado que o cache existe para evitar.
    # contagens_atualizando=True informa que os valores vão mudar quando o cache terminar.
    ult = db.scalar(select(Execucao).order_by(Execucao.id.desc()).limit(1))
    if contagens is None:
        # Contrato compatível: 0 não quebra frontend (valor.toLocaleString funciona), e d.sistemas === 0 cai no estado vazio
        return {
            "sistemas": 0, "tabelas": 0,
            "bronze": {"registros": 0},
            "silver": {"cidadaos": 0, "vinculos": 0, "pendentes": 0, "inconsistencias": 0},
            "gold": {"cidadaos": 0, "dados": 0},
            "ultima_execucao": _exec(ult) if ult else None,
            "contagens_atualizando": True,
        }
    return {
        **contagens,
        "ultima_execucao": _exec(ult) if ult else None,
        "contagens_atualizando": atualizando,
    }


def _exec(e: Execucao) -> dict:
    return {"id": e.id, "tipo": e.tipo, "status": e.status, "usuario": e.usuario, "iniciado_em": e.iniciado_em,
            "finalizado_em": e.finalizado_em, "lidos": e.lidos, "novos": e.novos, "atualizados": e.atualizados,
            "ignorados": e.ignorados, "lotes": e.lotes, "duplicados": e.duplicados, "pendentes": e.pendentes,
            "mensagem": e.mensagem, "erro": e.erro_publico(), "alerta": e.alerta_publico()}


# ---------- Catálogo ----------
def _sis(s: Sistema, tabs: list[TabelaCatalogo]) -> dict:
    return {"id": s.id, "codigo": s.codigo, "nome": s.nome, "descricao": s.descricao, "dominio": s.dominio, "ativo": s.ativo,
            "tabelas": [{"id": t.id, "nome": t.nome, "chave": t.chave, "campo_incremental": t.campo_incremental} for t in tabs]}


@api.get("/catalogo/sistemas")
def lista_sistemas(db: Session = Depends(get_db)):
    tabs = list(db.scalars(select(TabelaCatalogo).order_by(TabelaCatalogo.nome)))
    return [_sis(s, [t for t in tabs if t.sistema_id == s.id]) for s in db.scalars(select(Sistema).order_by(Sistema.codigo))]


@api.post("/catalogo/sistemas", status_code=201)
def cria_sistema(dados: SistemaIn, req: Request, u: Usuario = Depends(ADMIN), db: Session = Depends(get_db)):
    s = Sistema(**dados.model_dump())
    db.add(s)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(422, "Já existe sistema com esse código") from None
    audita(db, u.email, "alterar_catalogo", f"sistema:{s.codigo}", {"operacao": "criar", **dados.model_dump()}, _ip(req))
    return _sis(s, [])


@api.put("/catalogo/sistemas/{sid}")
def altera_sistema(sid: int, dados: SistemaIn, req: Request, u: Usuario = Depends(ADMIN), db: Session = Depends(get_db)):
    s = db.get(Sistema, sid) or _404()
    for k, v in dados.model_dump().items():
        setattr(s, k, v)
    audita(db, u.email, "alterar_catalogo", f"sistema:{s.codigo}", {"operacao": "alterar", **dados.model_dump()}, _ip(req))
    return _sis(s, list(db.scalars(select(TabelaCatalogo).where(TabelaCatalogo.sistema_id == sid))))


@api.post("/catalogo/sistemas/{sid}/tabelas", status_code=201)
def cria_tabela(sid: int, dados: TabelaIn, req: Request, u: Usuario = Depends(ADMIN), db: Session = Depends(get_db)):
    s = db.get(Sistema, sid) or _404()
    pol = politica(s.codigo)
    if pol is not None:
        try:
            pol.autoriza(dados.nome)
        except TabelaRecusada as exc:
            audita(db, u.email, "tabela_recusada", f"{s.codigo}.{dados.nome}", {"codigo": exc.codigo, "motivo": str(exc)},
                   _ip(req))
            raise HTTPException(422, {"codigo": exc.codigo, "mensagem": "Tabela recusada pela política de dados."}) from None
    t = TabelaCatalogo(sistema_id=sid, **dados.model_dump())
    db.add(t)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(422, "Tabela já cadastrada neste sistema") from None
    audita(db, u.email, "alterar_catalogo", f"tabela:{s.codigo}.{t.nome}", {"operacao": "criar", **dados.model_dump()}, _ip(req))
    return {"id": t.id, **dados.model_dump()}


def admin_auditado(req: Request, u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)) -> Usuario:
    """Como ADMIN, mas o 403 também fica auditado (rotas de carga por conector)."""
    if u.perfil != "admin":
        audita(db, u.email, "acesso_negado", req.url.path, {"perfil": u.perfil}, _ip(req))
        raise HTTPException(403, "Perfil sem permissão para esta ação")
    return u


def _404():
    raise HTTPException(404, "Não encontrado")


# ---------- Conectores e execuções ----------
@api.get("/conectores")
def conectores(db: Session = Depends(get_db)):
    """Um conector por sistema do catálogo, com status e última execução."""
    from app.services import contagens_cache
    from app.services.indicadores import contagens_por_sistema
    cfg = ConfigSqlServer.do_ambiente(get_settings())  # só lê variáveis de ambiente; não conecta na origem
    cont, atualizando = contagens_cache.obter(db, "conectores", contagens_por_sistema)
    bases = indicadores(db, cont, frio=cont is None)
    execs = list(db.scalars(select(Execucao).order_by(Execucao.id.desc()).limit(50)))
    lista = []
    for s, tabs in [(x["codigo"], x) for x in lista_sistemas(db)]:
        ult = next((e for e in execs if e.sistema in (s, "DEMO")), None)
        status = "Nunca executado" if ult is None else ("Com erro" if ult.status == "falha" else "Ativo")
        lista.append({**tabs, "status": status, "ultima_execucao": _exec(ult) if ult else None,
                      "credencial": "Configurada via variável de ambiente" if cfg.resumo_publico()["configurado"] else "Não configurada",
                      "amostra_limite": cfg.amostra_limite, **_banco_origem(s, db)})
    return {"conectores": lista, "execucoes": [_exec(e) for e in execs[:20]], "bases": bases,
            "totais": totais(bases), "carga_habilitada": carga_habilitada(),
            "contagens_atualizando": atualizando or cont is None}


def _id_conector(db: Session, conector: str) -> str:
    """Aceita o id do conector (saude/cemiterio/iss) ou o id numérico da base do catálogo (usa o `conjunto`)."""
    if conector.isdigit():
        b = db.get(BaseCatalogo, int(conector))
        return (b.conjunto or "") if b else ""
    return conector


def _banco_origem(codigo: str, db: Session | None = None) -> dict:
    """PB12: banco de origem do conector (nome do banco, nunca host/usuário). Sem #7, vem de SQLSERVER_DATABASE_<X>."""
    cid = next((k for k, (sis, _b) in cc.CONECTORES.items() if sis == codigo), None)
    if cid is None:
        return {}
    if cid in cc.CONECTORES_API:
        return {"conector_id": cid, "banco_origem": "API SIL", "banco_origem_esperado": cc.CONECTORES[cid][1],
                "banco_origem_fallback": False}
    c, fallback = cc.config_do_conector(cid, db)
    return {"conector_id": cid, "banco_origem": c.database, "banco_origem_esperado": cc.CONECTORES[cid][1],
            "banco_origem_fallback": fallback}


@api.post("/conectores/{conector}/testar")
def testar(conector: str, req: Request, u: Usuario = Depends(CARGA), db: Session = Depends(get_db)):
    if conector.lower() == "eddydata":
        from app.connectors.eddydata.conector import EddydataConnector
        r = EddydataConnector().testar_conexao()
        audita(db, u.email, "testar_conector", "conector:eddydata", {"ok": r["ok"]}, _ip(req))
        return r
    if db.scalar(select(Sistema).where(Sistema.codigo == conector)) is None and conector != "sqlserver":
        _404()
    r = SqlServerConnector(ConfigSqlServer.do_ambiente(get_settings()), nome=conector).testar_conexao()
    audita(db, u.email, "testar_conector", f"conector:{conector}", {"ok": r["ok"]}, _ip(req))
    return r


AMBIENTES_CARGA = ("dev", "test")  # allowlist explícita: APP_ENV ausente (padrão "prod") ou qualquer outro valor não carregam


def carga_habilitada() -> bool:
    return get_settings().app_env in AMBIENTES_CARGA


@api.post("/conectores/demo/executar")
def executa_demo(req: Request, dados: CargaIn | None = None, u: Usuario = Depends(CARGA), db: Session = Depends(get_db)):
    if not carga_habilitada():  # carga sintética: 404 fora de APP_ENV exatamente dev/test (auditado)
        audita(db, u.email, "carga_demo_negada", "conector:demo", {"ambiente": get_settings().app_env}, _ip(req))
        _404()
    completa = bool(dados and dados.completa)
    if completa and u.perfil != "admin":
        audita(db, u.email, "carga_completa_negada", "conector:demo", ip=_ip(req))
        raise HTTPException(403, "Carga acima do limite de amostra exige perfil admin")
    return _exec(executar_demo(db, u.email, completa=completa, conjunto=dados.conjunto if dados else "base"))


def _recusa_pausada(db: Session, u: Usuario, req: Request, conector: str, acao: str, evento: str) -> None:
    """CT26 v2: agenda com ativo=false -> 409 antes de qualquer execução; `forcar` não muda. Auditado, sem PII."""
    motivo = ccomp.motivo_pausada_agenda(db, conector, acao)
    if motivo:
        audita(db, u.email, evento, f"conector:{conector}", {"motivo": "agenda_pausada"}, _ip(req))
        raise HTTPException(409, motivo)


# Rotas fixas da SIL antes de /conectores/{conector}/amostra (a ordem decide o casamento).
@api.post("/conectores/sil/amostra", status_code=202)
def sil_amostra(req: Request, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """SIL9 (TL 27/10): amostra SIL (consultarlote, UM lote) só para admin, auditada, em background (202).
    Auditoria: usuário, horário (criado_em), id da execução e contagens; nunca documentos, URL ou credenciais."""
    from app.connectors.sil.cliente import SilDesabilitado
    from app.services import amostra_sil as sil
    audita(db, u.email, "amostra_sil_solicitada", "conector:sil", ip=_ip(req))
    _recusa_pausada(db, u, req, "sil", "amostra", "amostra_sil_recusada")
    try:
        ex = sil.iniciar_amostra(db, u.email)
    except SilDesabilitado as exc:
        audita(db, u.email, "amostra_sil_recusada", "conector:sil", {"motivo": "desligado"}, _ip(req))
        raise HTTPException(409, str(exc)) from None
    except sil.Conflito as exc:
        audita(db, u.email, "amostra_sil_conflito", "conector:sil", ip=_ip(req))
        raise HTTPException(409, str(exc)) from None
    audita(db, u.email, "amostra_sil_iniciada", f"execucao:{ex.id}", {"conector": "sil", "lotes": sil.lotes_por_execucao(),
                                                                     "aprovacao": "manual"},
           _ip(req))
    db.expire_all()  # disparo síncrono nos testes: devolve o estado final
    return _exec_sil(db.get(Execucao, ex.id))


def _exec_sil(ex: Execucao) -> dict:
    return {**_exec(ex), "etapa": ex.etapa, "atualizado_em": ex.atualizado_em, "em_andamento": ex.status == "em_andamento"}


@api.get("/conectores/sil/amostra/{eid}")
def sil_amostra_situacao(eid: int, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    from app.connectors.sil import carga
    ex = db.get(Execucao, eid)
    if ex is None or ex.tipo != carga.TIPO_EXECUCAO:
        _404()
    return _exec_sil(ex)


@api.post("/conectores/{conector}/amostra", status_code=202)
def amostra_conector(conector: str, req: Request, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """PB13: carga real por conector, só pela política de tabelas, TOP (AMOSTRA_LIMITE). Admin, auditado.
    TL 27/10: responde 202 com o id da execução e roda em background (como a carga completa); a tela acompanha por
    GET /conectores/{conector}/amostra/{id}. 404/409 continuam imediatos (validação e trava #20 antes do 202)."""
    conector = _id_conector(db, conector)
    audita(db, u.email, "amostra_conector_solicitada", f"conector:{conector}", ip=_ip(req))
    _recusa_pausada(db, u, req, conector, "amostra", "amostra_conector_recusada")
    try:
        ex = cc.iniciar_amostra(db, u.email, conector)
    except cc.ConectorDesconhecido:
        _404()
    except cc.SemMapeamento as exc:
        audita(db, u.email, "amostra_conector_recusada", f"conector:{conector}", {"motivo": "sem_mapeamento"}, _ip(req))
        raise HTTPException(409, str(exc)) from None
    except cc.Conflito as exc:
        audita(db, u.email, "amostra_conector_conflito", f"conector:{conector}", ip=_ip(req))
        raise HTTPException(409, str(exc)) from None
    audita(db, u.email, "amostra_conector_iniciada", f"execucao:{ex.id}",
           {"conector": conector, "aprovacao": "manual", **_origem_api(conector)},
           _ip(req))
    db.expire_all()  # se o disparo foi síncrono (testes), devolve o estado final
    return _exec_amostra(db.get(Execucao, ex.id))


def _origem_api(conector: str) -> dict:
    """SIL pela rota genérica (id "sil" ou id numérico da base "API SIL"): unificação TL 28/10, o leitor só fala
    com a SIL pelo ClienteSil (allowlist, sandbox primeiro) e lê no máximo SIL_MAX_LOTES_POR_EXECUCAO lotes."""
    if conector == "eddydata":
        from app.connectors.eddydata.config import ConfigEddydata
        return {"cliente": "ClienteEddydata", "allowlist": True, **ConfigEddydata.do_ambiente().resumo_publico()}
    if conector not in cc.CONECTORES_API:
        return {}
    from app.connectors.sil.config import ConfigSil
    return {"cliente": "ClienteSil", "allowlist": True,
            "max_lotes_por_execucao": ConfigSil.do_ambiente().max_lotes_por_execucao,
            **ConfigSil.do_ambiente().origem_publica()}


def _exec_amostra(ex: Execucao) -> dict:
    return {**_exec(ex), "etapa": ex.etapa, "processadas_etapa": ex.processadas_etapa, "total_etapa": ex.total_etapa,
            "atualizado_em": ex.atualizado_em, "em_andamento": ex.status == "em_andamento"}


@api.post("/conectores/{conector}/amostra/{eid}/aprovar")
def amostra_aprovar(conector: str, eid: int, req: Request, u: Usuario = Depends(admin_auditado),
                    db: Session = Depends(get_db)):
    """PR-A (CT2/CT4): "Aprovar amostra" libera a carga completa. Só admin, auditado (quem, quando, SHA). Não lê a origem."""
    conector = _id_conector(db, conector)
    if conector not in cc.CONECTORES:
        _404()
    _recusa_pausada(db, u, req, conector, "amostra", "amostra_aprovacao_recusada")
    try:
        return ccomp.aprovar_amostra(db, u.email, conector, eid, _ip(req))
    except ccomp.AprovacaoRecusada as exc:
        audita(db, u.email, "amostra_aprovacao_recusada", f"execucao:{eid}", {"conector": conector}, _ip(req))
        raise HTTPException(409, str(exc)) from None


@api.get("/conectores/{conector}/amostra/{eid}")
def amostra_situacao(conector: str, eid: int, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """Status da amostra em background: status, etapa (leitura/prata/ouro/concluida), contador e sinal de vida."""
    conector = _id_conector(db, conector)
    if conector not in cc.CONECTORES:
        _404()
    ex = db.get(Execucao, eid)
    if ex is None or ex.sistema != cc.CONECTORES[conector][0] or ex.tipo not in cc.TIPOS_AMOSTRA:
        _404()
    return _exec_amostra(ex)


@api.get("/conectores/sil/status")
def sil_status(u: Usuario = Depends(admin_auditado)):
    """Conector SIL (somente leitura): se está ligado e quais consultas estão mapeadas. Nunca devolve URL, id ou
    segredo; não chama a SIL."""
    from app.connectors.sil.cliente import GET_PERMITIDOS
    from app.connectors.sil.config import ConfigSil
    from app.connectors.sil.endpoints import ENDPOINTS
    return {**ConfigSil.do_ambiente().resumo_publico(), "rotas_permitidas": sorted(GET_PERMITIDOS),
            "endpoints": {n: {"caminho": e.caminho, "parametro": e.parametro, "paginado": e.paginado}
                          for n, e in ENDPOINTS.items()}}


@api.get("/conectores/{conector}/bloqueio")
def bloqueio_conector(conector: str, u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """CC12: execução (amostra ou completa) que segura o conector: tipo, início, última atividade e se é interrompível."""
    from app.services import trava as tv
    conector = _id_conector(db, conector)
    if conector not in cc.CONECTORES:
        _404()
    est = tv.estado(db, cc.CONECTORES[conector][0], tv.NOMES.get(conector, conector))
    if est is not None:
        est["pode_interromper"] = u.perfil == "admin" and est["parada"]
    return {"conector": conector, "bloqueio": est}


@api.post("/conectores/{conector}/execucoes/{eid}/interromper")
def interromper_execucao(conector: str, eid: int, dados: InterromperIn, req: Request,
                         u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """CC12: admin interrompe a execução parada (sem processo vivo ou sem atividade além de SIGPMF_CARGA_ALERTA_MIN).
    Motivo obrigatório, auditado. Nada é apagado; a próxima carga começa sem limpar a bronze."""
    from app.services import carga_gestaoescolar as cge
    from app.services import trava as tv
    conector = _id_conector(db, conector)
    if conector in ("educacao", "gestaoescolar"):  # carga completa da educação (fora de cc.CONECTORES)
        sistema, tipos = cge.SISTEMA, (cge.TIPO_COMPLETA,)
    elif conector in cc.CONECTORES:
        sistema, tipos = cc.CONECTORES[conector][0], tv.TIPOS_CARGA
    else:
        _404()
    ex = db.get(Execucao, eid)
    if ex is None or ex.sistema != sistema or ex.tipo not in tipos:
        _404()
    if ex.status != "em_andamento":
        raise HTTPException(409, "Esta execução não está em andamento.")
    viva = not tv.trava_livre(db, sistema)
    alerta = get_settings().carga_alerta_min
    if viva and tv.parada_min(ex) <= alerta:
        audita(db, u.email, "interromper_execucao_recusado", f"execucao:{eid}", {"motivo": "com_atividade"}, _ip(req))
        raise HTTPException(409, f"A {tv.tipo_rotulo(ex)} tem atividade nos últimos {alerta} min; aguarde ou cancele.")
    tv.interromper(db, ex, u.email, dados.motivo, automatico=False, ip=_ip(req))
    db.commit()
    return {"id": ex.id, "status": ex.status, "mensagem": ex.mensagem}


@api.post("/conectores/{base_id:int}/executar")
def executa_base(base_id: int, req: Request, dados: ExecutarBaseIn | None = None, u: Usuario = Depends(usuario_atual),
                 db: Session = Depends(get_db)):
    """Puxar e processar uma base do catálogo (só admin, sempre auditado).
    amostra: limite AMOSTRA_LIMITE; completa: só depois de uma amostra bem-sucedida; reprocessar: refaz prata/ouro
    a partir do bronze, sem ler a origem. Reusa executar_demo (OrigemMock sintética nesta entrega)."""
    if not carga_habilitada():  # carga real em preparação: rota inexistente fora de dev/test
        _404()
    modo = dados.modo if dados else "amostra"
    if u.perfil != "admin":  # 403 de perfil também fica auditado
        audita(db, u.email, "executar_conector_negado", f"base_id:{base_id}", {"modo": modo, "motivo": "perfil",
                                                                              "perfil": u.perfil}, _ip(req))
        raise HTTPException(403, "Perfil sem permissão para esta ação")
    b = db.get(BaseCatalogo, base_id) or _404()
    motivo = bloqueio(b)
    if motivo is not None:
        audita(db, u.email, "executar_conector_negado", f"base:{b.nome}", {"status": b.status, "modo": modo, "motivo": motivo},
               _ip(req))
        raise HTTPException(422 if b.status == "excluido" else 409, f"{b.nome}: {motivo}.")
    execs = list(db.scalars(select(Execucao).where(Execucao.sistema.is_not(None)).order_by(Execucao.id.desc()).limit(500)))
    if modo == "completa":
        a = ultima_execucao(execs, b, TIPOS_AMOSTRA)
        if a is None or a.status not in ("sucesso", "sem_novidades"):
            audita(db, u.email, "executar_conector_negado", f"base:{b.nome}", {"modo": modo, "motivo": "sem amostra"}, _ip(req))
            raise HTTPException(409, "Carga completa libera depois de uma amostra concluída.")
    audita(db, u.email, "executar_conector", f"base:{b.nome}", {"conjunto": b.conjunto, "modo": modo}, _ip(req))
    if modo == "reprocessar":
        return _exec(_reprocessa(db, u.email, b.conjunto.upper()))
    return _exec(executar_demo(db, u.email, completa=modo == "completa", conjunto=b.conjunto))


def _reprocessa(db: Session, usuario: str, sistema: str) -> Execucao:
    ex = Execucao(tipo="reprocessamento", sistema=sistema, status="em_andamento", usuario=usuario)
    db.add(ex)
    db.commit()
    try:
        sres = processamento.reconstruir(db)
        gres = visao.reconstruir(db)
        ex.status, ex.mensagem = "sucesso", f"silver={sres} gold={gres}"
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        ex = db.get(Execucao, ex.id)
        ex.status, ex.mensagem = "falha", f"Falha: {type(exc).__name__}"
    ex.finalizado_em = datetime.now(UTC)
    audita(db, usuario, "reprocessamento_executado", f"execucao:{ex.id}", {"status": ex.status}, commit=False)
    db.commit()
    return ex


@api.post("/conectores/{conector}/diagnostico")
def diagnostico_conector(conector: str, req: Request, u: Usuario = Depends(admin_auditado),
                         db: Session = Depends(get_db)):
    """Testar conexão: SELECT 1 + DB_NAME() pelo guard. Admin, auditado; só o nome do banco volta."""
    conector = _id_conector(db, conector)
    if conector not in cc.CONECTORES:
        _404()
    cfg, fallback = cc.config_do_conector(conector, db)
    r = _diagnostica(conector, cfg, fallback)
    audita(db, u.email, "diagnostico_conector", f"conector:{conector}", {"ok": r["ok"]}, _ip(req))
    return r


def _diagnostica(conector: str, cfg, fallback: bool) -> dict:
    """Conexão (SELECT 1 + DB_NAME()) e estrutura (política x INFORMATION_SCHEMA), tudo pelo guard."""
    from app.connectors.sqlserver.politicas import politica as pol_de
    from app.services.diagnostico import categoria, motivo
    if conector in cc.CONECTORES_API:  # REST: autenticar já é o teste (não há estrutura SQL a comparar)
        r = cc.leitor_de(conector, cfg).diagnostico()
        r.update({"conector": conector, "banco_configurado": r.get("banco") or "API",
                  "banco_fallback": False, "estrutura": None})
        return r
    con = SqlServerConnector(cfg, nome=conector)
    r = con.diagnostico()
    r.update({"conector": conector, "banco_configurado": cfg.database, "banco_fallback": fallback, "estrutura": None})
    if r["ok"]:
        try:
            r["estrutura"] = con.verificar_estrutura(pol_de(cc.CONECTORES[conector][0]))
            r["ok"] = r["estrutura"]["ok"]
        except Exception as exc:  # noqa: BLE001
            c = categoria(exc)
            r["ok"] = False
            r["estrutura"] = {"ok": False, "erro": {"classe": c["classe"], "numero": c["numero"],
                                                    "motivo": motivo(c["classe"], c["numero"], None, c["objeto"],
                                                                     origem=c.get("origem"))}}
    return r


@api.post("/conectores/diagnostico")
def diagnostico_todos(req: Request, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """Todos os conectores numa resposta: tabelas e colunas da política que faltam na origem."""
    out = {}
    for cid in cc.CONECTORES:
        cfg, fallback = cc.config_do_conector(cid, db)
        out[cid] = _diagnostica(cid, cfg, fallback)
    audita(db, u.email, "diagnostico_conectores", "conectores", {k: v["ok"] for k, v in out.items()}, _ip(req))
    return {"ok": all(v["ok"] for v in out.values()), "conectores": out}


def _conector_completa(db: Session, conector: str) -> str:
    conector = _id_conector(db, conector)
    if conector not in cc.CONECTORES:
        _404()
    return conector


@api.get("/conectores/{conector}/completa")
def completa_situacao(conector: str, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """Liberação (CC1), progresso da carga em andamento e card final (lidos/bronze/prata/pendências/reconciliação)."""
    return ccomp.situacao(db, _conector_completa(db, conector))


@api.get("/conectores/{conector}/completa/estimativa")
def completa_estimativa(conector: str, req: Request, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """CC2: COUNT(*) da origem por tabela (pelo guard) para a confirmação."""
    conector = _conector_completa(db, conector)
    motivo = ccomp.motivo_bloqueio(db, conector)
    if motivo:
        raise HTTPException(409, motivo)
    try:
        return ccomp.estimativa(db, conector)
    except ccomp.CheckpointIncompativel as exc:
        audita(db, u.email, "carga_completa_checkpoint_incompativel", f"conector:{conector}",
               {"motivo": "checkpoint_ordem_antiga"}, _ip(req))
        raise HTTPException(409, str(exc)) from None
    except ccomp.ChaveInvalida as exc:
        audita(db, u.email, "carga_completa_chave_invalida", f"conector:{conector}", {"motivo": str(exc)}, _ip(req))
        raise HTTPException(409, str(exc)) from None
    except Exception as exc:  # noqa: BLE001 - nunca devolve host/usuário; só o motivo seguro
        from app.services.diagnostico import categoria, motivo
        c = categoria(exc)
        audita(db, u.email, "carga_completa_estimativa_falhou", f"conector:{conector}", {"classe": c["classe"]}, _ip(req))
        raise HTTPException(502, "Não foi possível contar as linhas da origem: "
                                 f"{motivo(c['classe'], c['numero'], c['tabela'], c['objeto'], origem=c.get('origem'))}") from None


@api.post("/conectores/{conector}/completa", status_code=202)
def completa_conector(conector: str, req: Request, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """Carga completa real (CC3): background, lotes com checkpoint, cancelável. Só admin (CC5), auditada (CC4)."""
    conector = _conector_completa(db, conector)
    audita(db, u.email, "carga_completa_solicitada", f"conector:{conector}", ip=_ip(req))
    _recusa_pausada(db, u, req, conector, "completa", "carga_completa_negada")
    try:
        ex = ccomp.iniciar(db, u.email, conector)
    except ccomp.Bloqueado as exc:
        audita(db, u.email, "carga_completa_negada", f"conector:{conector}", {"motivo": str(exc)}, _ip(req))
        raise HTTPException(409, str(exc)) from None
    except cc.Conflito as exc:
        audita(db, u.email, "carga_completa_conflito", f"conector:{conector}", ip=_ip(req))
        raise HTTPException(409, str(exc)) from None
    audita(db, u.email, "carga_completa_iniciada", f"execucao:{ex.id}", {"conector": conector, **_origem_api(conector)},
           _ip(req))
    return ccomp.situacao(db, conector)


@api.post("/conectores/{conector}/historica", status_code=202)
def historica_conector(conector: str, req: Request, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """Backfill da conta corrente da dívida: uma fatia, retomável do checkpoint. Só admin, auditada."""
    conector = _conector_completa(db, conector)
    if conector != "divida":
        raise HTTPException(404, "A carga histórica por fatia existe só para a dívida.")
    audita(db, u.email, "carga_historica_solicitada", f"conector:{conector}", ip=_ip(req))
    _recusa_pausada(db, u, req, conector, "completa", "carga_historica_negada")
    try:
        ex = ccomp.iniciar(db, u.email, conector, modo="historica")
    except ccomp.Bloqueado as exc:
        audita(db, u.email, "carga_historica_negada", f"conector:{conector}", {"motivo": str(exc)}, _ip(req))
        raise HTTPException(409, str(exc)) from None
    except cc.Conflito as exc:
        audita(db, u.email, "carga_historica_conflito", f"conector:{conector}", ip=_ip(req))
        raise HTTPException(409, str(exc)) from None
    audita(db, u.email, "carga_historica_iniciada", f"execucao:{ex.id}", {"conector": conector}, _ip(req))
    return ccomp.situacao(db, conector)


@api.get("/conectores/{conector}/completa/quarentena")
def completa_quarentena(conector: str, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """CC9.2: linhas em quarentena (chave nula), só admin, sem valores da linha."""
    return {"linhas": ccomp.quarentena(db, _conector_completa(db, conector))}


@api.post("/conectores/{conector}/completa/retomar-camadas", status_code=202)
def completa_retomar_camadas(conector: str, req: Request, u: Usuario = Depends(admin_auditado),
                             db: Session = Depends(get_db)):
    """CC7: carga interrompida com a leitura concluída retoma só prata e ouro a partir da bronze (sem reler a origem)."""
    conector = _conector_completa(db, conector)
    audita(db, u.email, "carga_completa_retomar_camadas_solicitada", f"conector:{conector}", ip=_ip(req))
    _recusa_pausada(db, u, req, conector, "completa", "carga_completa_negada")
    try:
        ex = ccomp.iniciar(db, u.email, conector, somente_camadas=True)
    except ccomp.Bloqueado as exc:
        audita(db, u.email, "carga_completa_negada", f"conector:{conector}", {"motivo": str(exc)}, _ip(req))
        raise HTTPException(409, str(exc)) from None
    except cc.Conflito as exc:
        audita(db, u.email, "carga_completa_conflito", f"conector:{conector}", ip=_ip(req))
        raise HTTPException(409, str(exc)) from None
    audita(db, u.email, "carga_completa_retomada_camadas", f"execucao:{ex.id}", {"conector": conector}, _ip(req))
    return ccomp.situacao(db, conector)


@api.post("/conectores/{conector}/completa/camadas-parcial", status_code=202)
def completa_camadas_parcial(conector: str, req: Request, u: Usuario = Depends(admin_auditado),
                             db: Session = Depends(get_db)):
    """TL 30/10 (PP1–PP5): prata e ouro sobre a bronze de uma leitura parcial, sem ler a origem e sem mexer no
    checkpoint. Roda com a agenda desligada (de propósito); 409 só com outra execução em andamento. Auditado."""
    conector = _conector_completa(db, conector)
    audita(db, u.email, "camadas_parcial_solicitada", f"conector:{conector}", {"usuario_id": u.id}, _ip(req))
    try:
        ex = ccomp.iniciar_camadas_parcial(db, u.email, conector)
    except ccomp.Bloqueado as exc:
        audita(db, u.email, "camadas_parcial_negada", f"conector:{conector}", {"usuario_id": u.id, "motivo": str(exc)},
               _ip(req))
        raise HTTPException(409, str(exc)) from None
    except cc.Conflito as exc:
        audita(db, u.email, "camadas_parcial_conflito", f"conector:{conector}", {"usuario_id": u.id}, _ip(req))
        raise HTTPException(409, str(exc)) from None
    audita(db, u.email, "camadas_parcial_iniciada", f"execucao:{ex.id}", {"conector": conector, "usuario_id": u.id},
           _ip(req))
    return ccomp.situacao(db, conector)


@api.post("/conectores/{conector}/completa/cancelar")
def completa_cancelar(conector: str, req: Request, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """Para no próximo lote; nada do que já entrou é apagado (o checkpoint permite retomar)."""
    conector = _conector_completa(db, conector)
    ex = ccomp.cancelar(db, conector)
    if ex is None:
        raise HTTPException(409, "Não há carga completa em andamento.")
    audita(db, u.email, "carga_completa_cancelamento_pedido", f"execucao:{ex.id}", ip=_ip(req))
    return ccomp.situacao(db, conector)


@api.get("/sistema/recursos")
def sistema_recursos(u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """RS1/RS5: disco (volume srvdisk), memória do container e tamanho do banco por camada. Só admin."""
    from app.core import recursos
    return recursos.publico(db)


@api.post("/conectores/iss/municipes/executar", status_code=202)
def executa_municipe(req: Request, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """Compatibilidade com o #6: a carga real só passa pela amostra por conector (PB13), admin e auditada."""
    return amostra_conector("iss", req, u, db)


@api.get("/execucoes/{eid}/logs")
def logs(eid: int, db: Session = Depends(get_db)):
    return [{"nivel": x.nivel, "mensagem": x.mensagem, "criado_em": x.criado_em}
            for x in db.scalars(select(Log).where(Log.execucao_id == eid).order_by(Log.id))]


# ---------- Silver / Gold / Simulador ----------
def _cpfs(db: Session, cids: list[str]) -> dict[str, str]:
    return {i.cidadao_id: i.valor for i in db.scalars(select(Identificador).where(
        Identificador.cidadao_id.in_(cids), Identificador.tipo == "cpf"))}


def _filtra_acesso(q, db: Session, u: Usuario, a: "acs.Acesso"):
    """PR-06: lista só cidadãos com domínio cuja secretaria dona é do usuário; menores só para Educação/prefeito."""
    if not a.ativo or a.dominios is None:
        return q
    from datetime import date as _date

    from sqlalchemy import String, cast, literal
    from sqlalchemy.dialects.postgresql import ARRAY, JSONB
    q = q.where(cast(CidadaoSistemas.dominios, JSONB).op("?|")(cast(literal(sorted(a.dominios)), ARRAY(String))))
    if not acs.ve_menores(db, u):
        h = _date.today()
        try:
            corte = h.replace(year=h.year - 18)
        except ValueError:  # 29/02
            corte = h.replace(year=h.year - 18, day=28)
        q = q.where(CidadaoSistemas.cidadao_id.in_(select(Cidadao.cidadao_id).where(Cidadao.data_nascimento <= corte)))
    return q


@api.get("/silver/cidadaos")
def silver_cidadaos(req: Request, busca: str | None = None, limite: int = 50, offset: int = 0,
                    u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    a = acs.exige_lista(db, u, req, "lista_cidadaos")
    return _lista_cidadaos(db, u, a, busca, limite, offset)



def _lista_cidadaos(db: Session, u: Usuario, a, busca: str | None, limite: int, offset: int) -> list[dict]:
    q = _filtra_acesso(select(CidadaoSistemas).order_by(CidadaoSistemas.nome), db, u, a)
    digitos = normaliza(busca)
    if busca and digitos and len(digitos) == 11:  # busca pelo CPF completo (resposta continua mascarada)
        q = q.where(CidadaoSistemas.cidadao_id.in_(select(Identificador.cidadao_id).where(Identificador.valor == digitos)))
    elif busca:
        q = q.where(CidadaoSistemas.nome.ilike(f"%{busca}%"))
    rows = list(db.scalars(q.limit(min(limite, 200)).offset(offset)))
    cpfs = _cpfs(db, [r.cidadao_id for r in rows])
    return [{"cidadao_id": r.cidadao_id, "nome": r.nome, "cpf": mascara(cpfs.get(r.cidadao_id)), "sistemas": r.sistemas,
             "dominios": [d for d in (r.dominios or []) if a.ve(d)], "atualizado_em": r.atualizado_em} for r in rows]


@api.get("/silver/cidadaos.csv", response_class=PlainTextResponse)
def exporta_csv(req: Request, u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    a = acs.exige_lista(db, u, req, "lista_cidadaos_csv")
    rows = _lista_cidadaos(db, u, a, None, 200, 0)
    linhas = ["cidadao_id;nome;cpf;sistemas"] + [
        f"{r['cidadao_id']};{r['nome']};{r['cpf'] or ''};{','.join(r['sistemas'])}" for r in rows]
    return "\n".join(linhas) + "\n"


@api.get("/silver/lancamentos-invalidos.csv", response_class=PlainTextResponse)
def exporta_lancamentos_invalidos(req: Request, u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Lançamentos fora da faixa de exercício ou vencimento. Só admin_lgpd, com motivo. Sem correção da prata."""
    import csv
    import io

    from app.silver.faixa_lancamento import fora_exercicio, fora_vencimento
    if u.perfil != "admin_lgpd":
        raise HTTPException(403, "Só o perfil admin_lgpd exporta lançamentos fora da faixa.")
    motivo = (req.headers.get("x-sigpmf-motivo") or "").strip()
    if len(motivo) < acs.MOTIVO_MIN:
        audita(db, u.email, "exporta_lancamentos_invalidos_recusado", "lancamentos_invalidos",
               {"motivo": "motivo_curto"}, _ip(req))
        raise HTTPException(400, f"Informe o motivo (mínimo de {acs.MOTIVO_MIN} caracteres).")
    audita(db, u.email, "exporta_lancamentos_invalidos", "lancamentos_invalidos", {"motivo": motivo[:300]}, _ip(req))
    rows = db.execute(select(Lancamento.contribuinte, Lancamento.exercicio, Lancamento.tributo, Lancamento.parcela)
                      .where(or_(fora_exercicio(), fora_vencimento()))
                      .order_by(Lancamento.exercicio, Lancamento.tributo, Lancamento.parcela, Lancamento.id))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["contribuinte", "exercicio", "tributo", "parcela"])
    for contribuinte, exercicio, tributo, parcela in rows:
        w.writerow([contribuinte or "", exercicio, tributo or "", parcela if parcela is not None else ""])
    return buf.getvalue()


@api.get("/silver/pendencias", dependencies=[Depends(acs.dom_ou_lgpd("qualidade_dados"))])
def pendencias(db: Session = Depends(get_db)):
    return [{"id": p.id, "sistema": p.sistema, "tabela": p.tabela, "chave_origem": p.chave_origem, "motivo": p.motivo,
             "nome": p.nome, "candidatos": p.candidatos, "detalhe": p.detalhe, "status": p.status}
            for p in db.scalars(select(CorrelacaoPendente).order_by(CorrelacaoPendente.id))]


@api.get("/silver/municipes", dependencies=[Depends(dom("tributario"))])
def silver_municipes(tipo: str | None = None, limite: int = 50, offset: int = 0, db: Session = Depends(get_db)):
    """M7: documento sempre mascarado; empresas (J) não têm cidadao_id (M3)."""
    q = select(Municipe).order_by(Municipe.nome, Municipe.documento)
    if tipo:
        q = q.where(Municipe.tipo == tipo)
    return [{"documento": mascara_documento(m.documento), "tipo": m.tipo, "tipo_pessoa": m.tipo_pessoa, "nome": m.nome,
             "data_nascimento": m.data_nascimento, "data_alteracao": m.data_alteracao, "cidadao_id": m.cidadao_id,
             "confianca": m.confianca} for m in db.scalars(q.limit(min(limite, 200)).offset(offset))]


from app.identity.nome import PERFIL_REVELA_EMPRESA, mascara_nome, mascara_texto  # noqa: E402  (reexporta mascara_nome)


@api.get("/silver/municipes/pendencias", dependencies=[Depends(dom("tributario"))])
def municipes_pendencias(u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """M10: perfil leitura recebe 403; operador/admin veem documento e nome só mascarados (só admin_lgpd vê o nome) (a pendência guarda apenas
    a máscara; a chave é um hash)."""
    if u.perfil == "leitura":
        raise HTTPException(403, "Perfil leitura não acessa pendências de Munícipe")
    revela = u.perfil == "admin_lgpd"  # ressalva 3 do Tester: nome só em claro para admin_lgpd
    return [{"chave": p.chave, "motivo": p.motivo, "tipo_pessoa": p.tipo_pessoa,
             "nome": p.nome if revela else mascara_nome(p.nome), "documento": p.documento_mascarado,
             "status": p.status}
            for p in db.scalars(select(MunicipePendencia).order_by(MunicipePendencia.chave))]


_LIMPA_DOC = re.compile(r"[\s.\-/]")


@api.get("/silver/empresas", dependencies=[Depends(dom("tributario"))])
def silver_empresas(req: Request, busca: str = "", u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """CN4: empresa pelo CNPJ completo (numérico ou alfanumérico, CN1), pela raiz do CNPJ (8 posições, matriz e filiais)
    ou pelo CCM da SIL. Junta SIL (empresas_sil), ISS (municipes PJ) e IPTU (possuidor PJ). Não busca por nome: a razão
    social sai mascarada (SIL16) e a busca por nome a revelaria. A auditoria guarda o modo e a quantidade, nunca o CNPJ."""
    from app.identity import documento as docmod
    from app.models.camadas import EmpresaSil, ImovelPossuidor
    from app.services.vinculos import mascara_doc
    termo = _LIMPA_DOC.sub("", busca or "").upper()
    ccm = int(termo) if termo.isdigit() and len(termo) <= 9 else None
    if re.fullmatch(r"[0-9A-Z]{12}[0-9]{2}", termo):
        if not docmod.cnpj_valido(termo):
            raise HTTPException(400, "CNPJ inválido: confira os dígitos verificadores.")
        modo, casa = "cnpj", (lambda col: col == termo)
    elif re.fullmatch(r"[0-9A-Z]{8}", termo):
        modo, casa = "raiz", (lambda col: col.like(f"{termo}%") & (func.length(col) == 14))
    elif ccm is not None:
        modo, casa = "ccm", None
    else:
        raise HTTPException(400, "Informe o CNPJ completo (14 posições), a raiz do CNPJ (8) ou o CCM. Para CPF, use a busca de cidadão.")
    docs: set[str] = set()
    sil_sem_doc: list = []
    if casa is not None:
        docs |= set(db.scalars(select(EmpresaSil.documento).where(casa(EmpresaSil.documento)).limit(200)))
        docs |= set(db.scalars(select(Municipe.documento).where(casa(Municipe.documento), Municipe.tipo_pessoa == "J").limit(200)))
        docs |= set(db.scalars(select(ImovelPossuidor.documento).where(casa(ImovelPossuidor.documento)).limit(200)))
    if ccm is not None:  # 8 dígitos podem ser raiz ou CCM: procura os dois
        for e in db.scalars(select(EmpresaSil).where(EmpresaSil.ccm == ccm)):
            if e.documento and len(e.documento) == 14:
                docs.add(e.documento)
            else:
                sil_sem_doc.append(e)
    out = []
    for doc in sorted(d for d in docs if d)[:50]:
        sil = list(db.scalars(select(EmpresaSil).where(EmpresaSil.documento == doc).order_by(EmpresaSil.ccm)))
        mun = db.get(Municipe, doc)
        imoveis = db.scalar(select(func.count(func.distinct(ImovelPossuidor.codi)))
                            .where(ImovelPossuidor.documento == doc, ImovelPossuidor.ativo.is_(True))) or 0
        nome = next((e.nome for e in sil if e.nome), None) or (mun.nome if mun else None)
        fontes = [f for f, tem in (("SIL", sil), ("ISS", mun), ("IPTU", imoveis)) if tem]
        out.append({"documento": mascara_doc(doc), "tipo_pessoa": "PJ", "nome": mascara_nome(nome), "ccms": [e.ccm for e in sil],
                    "possui_debito": any(e.possui_debito for e in sil) if sil else None, "imoveis_ativos": imoveis,
                    "fontes": fontes, "mascarado": True})
    out += [{"documento": mascara_doc(e.documento) if e.documento else "—", "tipo_pessoa": e.tipo_pessoa, "nome": mascara_nome(e.nome), "ccms": [e.ccm], "possui_debito": e.possui_debito,
             "imoveis_ativos": 0, "fontes": ["SIL"], "mascarado": True} for e in sil_sem_doc]
    audita(db, u.email, "busca_empresa", "empresas", {"modo": modo, "resultados": len(out)}, _ip(req))
    return out


@api.get("/silver/inconsistencias", dependencies=[Depends(acs.dom_ou_lgpd("qualidade_dados"))])
def inconsistencias(db: Session = Depends(get_db)):
    return [{"id": i.id, "cidadao_id": i.cidadao_id, "sistema": i.sistema, "chave_origem": i.chave_origem, "tipo": i.tipo,
             "campo": i.campo, "detalhe": i.detalhe} for i in db.scalars(select(Inconsistencia).order_by(Inconsistencia.id))]


def _cns_mascarado(db: Session, cid: str) -> str | None:
    from app.identity.cns import mascara as mascara_cns
    return mascara_cns(db.scalar(select(Identificador.valor).where(Identificador.cidadao_id == cid, Identificador.tipo == "cns").limit(1)))


@api.get("/gold/ficha/fontes")
def fontes_da_ficha(_u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Quais áreas da ficha já têm base carregada (sem dado de pessoa): separa "não tem" de "ainda não sabemos"."""
    from app.services import ficha_cidadao
    return ficha_cidadao.fontes(db)


@api.get("/gold/cidadaos/{cid}/cemiterio")
def cemiterio_do_cidadao(cid: str, req: Request, u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Túmulos em que o cidadão é titular ou autorizado, compra em leilão e sepultamento (óbito confirmado)."""
    from app.services import ficha_cidadao
    acs.exige(db, u, req, "cemiterio", dominios=["cemiterio"], alvo=f"cidadao:{cid}", menor=_menor_cid(db, cid))
    db.get(CidadaoSistemas, cid) or db.get(Cidadao, cid) or _404()
    from app.gold.procedencia import carimbo, marco_ouro
    r = ficha_cidadao.cemiterio(db, cid)
    audita(db, u.email, "consulta_cemiterio", f"cidadao:{cid}", {k: len(v) for k, v in r.items()}, _ip(req))
    return {"cidadao_id": cid, "procedencia": carimbo("CEMITERIO", marco_ouro(db, cid, "CEMITERIO")), **r}


@api.get("/gold/cidadaos/{cid}/cemiterio/titulares")
def titulares_da_sepultura(cid: str, req: Request, cod: str = "", quadra: str = "", sepultura: str = "",
                           u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Titulares da sepultura (ativos e inativos). Mesma autorização da ficha de cemitério.

    Só nome, situação (Ativo/Inativo) e se é o atual. Sem CPF, documento, data ou motivo.
    """
    from app.services import ficha_cidadao
    acs.exige(db, u, req, "cemiterio", dominios=["cemiterio"], alvo=f"cidadao:{cid}", menor=_menor_cid(db, cid))
    db.get(CidadaoSistemas, cid) or db.get(Cidadao, cid) or _404()
    itens = ficha_cidadao.titulares_sepultura(db, cod, quadra, sepultura)
    audita(db, u.email, "consulta_cemiterio_titulares", f"cidadao:{cid}", {"total": len(itens)}, _ip(req))
    return {"titulares": itens}


@api.get("/gold/cidadaos/{cid}")
def simulador(cid: str, req: Request, u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    sec = acs.exige(db, u, req, "ficha", dominios=_dominios_cid(db, cid), alvo=f"cidadao:{cid}", menor=_menor_cid(db, cid),
                    revelou_cpf=acs.rbac_ativo())
    c = db.get(CidadaoSistemas, cid) or _404()
    audita(db, u.email, "consulta_ficha", f"cidadao:{cid}", ip=_ip(req))  # FC4: toda abertura de ficha fica registrada
    dados = [d for d in db.scalars(select(DadoGold).where(DadoGold.cidadao_id == cid).order_by(DadoGold.dominio, DadoGold.campo))
             if sec.ve(d.dominio)]
    ends = list(db.scalars(select(Endereco).where(Endereco.cidadao_id == cid).order_by(Endereco.fonte_atualizado_em.desc())))
    return {"cidadao_id": cid, "nome": c.nome or "", "cpf": (_cpfs(db, [cid]).get(cid) if sec.sem_mascara else mascara(_cpfs(db, [cid]).get(cid))),
            "cns": _cns_mascarado(db, cid) if sec.ve("saude") else None, "ve_cadastro": sec.ve("identificacao"),
            "cpf_mascarado": not sec.sem_mascara, "sistemas": (c.sistemas or []) if sec.dominios is None else [],
            "dominios": [d for d in (c.dominios or []) if sec.ve(d)],
            "dados": [dado_com_rotulo({"dominio": d.dominio, "campo": d.campo,
                                        "valor": (normaliza_data_iso(d.valor) or d.valor) if d.campo in CAMPOS_DATA else d.valor,
                                        "fonte": d.sistema, "atualizado_em": d.fonte_atualizado_em}) for d in dados],
            # EN8: 2 linhas (o texto da Saúde vem com "\n"); origem_endereco só diz de qual bloco veio (geral/outro)
            "enderecos": [{"valor": e.logradouro, "linhas": (e.logradouro or "").split("\n") if e.logradouro else [],
                           "fonte": e.sistema, "atualizado_em": e.fonte_atualizado_em,
                           "mais_recente": e.mais_recente, "origem_endereco": e.origem_endereco} for e in ends]}


@api.get("/gold/cidadaos/{cid}/genealogia")
def genealogia_do_cidadao(cid: str, req: Request, u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Ascendentes e descendentes (2 níveis) lidos de gold.genealogia_arestas.

    Se a tabela ainda não foi populada ou a consulta passa de 10s, responde 503 com estado indisponível
    em vez de varrer a cidade.
    """
    from app.genealogia.arvore import montar
    from app.genealogia.leitura import ArvoreIndisponivel
    acs.exige(db, u, req, "ficha", dominios=_dominios_cid(db, cid), alvo=f"cidadao:{cid}", menor=_menor_cid(db, cid))
    db.get(CidadaoSistemas, cid) or db.get(Cidadao, cid) or _404()
    try:
        r = montar(db, cid)
    except ArvoreIndisponivel as exc:
        db.rollback()
        audita(db, u.email, "consulta_genealogia", f"cidadao:{cid}",
               {"estado": "indisponivel", "motivo": exc.motivo}, _ip(req))
        return JSONResponse(status_code=503, content={
            "estado": "indisponivel", "motivo": exc.motivo, "mensagem": exc.mensagem})
    audita(db, u.email, "consulta_genealogia", f"cidadao:{cid}",
           {"ascendentes": len(r["ascendentes"]), "descendentes": len(r["descendentes"])}, _ip(req))
    return r


def _resposta_empresa(cid: str, ativo: bool, cnpj: str) -> dict:
    """Documento mascarado. O CNPJ completo fica só na auditoria, não na resposta nem em log."""
    return {"cidadao_id": cid, "ativo": ativo, "documento": mascara_documento(cnpj)}


@api.post("/gold/cidadaos/{cid}/empresa")
def confirmar_empresa_cidadao(cid: str, dados: EmpresaVinculoIn, req: Request,
                              u: Usuario = Depends(ADMIN), db: Session = Depends(get_db)):
    """Admin confirma a ligação do cidadão à empresa. Grava auditoria e chama liga_cidadao_empresa."""
    from app.silver.confirmacao_empresa import confirmar
    _lig, documento = confirmar(db, cidadao_id=cid, cnpj=dados.cnpj)
    audita(db, u.email, "liga_cidadao_empresa", f"cidadao:{cid}",
           {"cnpj": documento, "motivo": dados.motivo.strip()}, _ip(req))
    return _resposta_empresa(cid, True, documento)


@api.delete("/gold/cidadaos/{cid}/empresa")
def desfazer_empresa_cidadao(cid: str, dados: EmpresaVinculoIn, req: Request,
                             u: Usuario = Depends(ADMIN), db: Session = Depends(get_db)):
    """Admin desfaz a ligação. A linha do vínculo fica inativa e a auditoria anterior permanece."""
    from app.silver.confirmacao_empresa import desfazer
    _lig, documento = desfazer(db, cidadao_id=cid, cnpj=dados.cnpj, usuario=u.email, motivo=dados.motivo)
    audita(db, u.email, "desfaz_cidadao_empresa", f"cidadao:{cid}",
           {"cnpj": documento, "motivo": dados.motivo.strip()}, _ip(req))
    return _resposta_empresa(cid, False, documento)


def _empresa_sil(e, *, revela: bool) -> dict:
    """SIL16: empresa da SIL para a ficha. Documento sempre mascarado; razão social, endereço e bairro só com revela."""
    from app.services.vinculos import mascara_doc
    return {"ccm": e.ccm, "nome": e.nome if revela else mascara_nome(e.nome), "documento": mascara_doc(e.documento),
            "possui_debito": e.possui_debito, "endereco": mascara_texto(e.endereco, revela),
            "bairro": mascara_texto(e.bairro, revela), "mascarado": not revela}


@api.post("/gold/cidadaos/{cid}/tributario/revelar-empresas")
def tributario_revelar_empresas(cid: str, req: Request, dados: RevelarIn | None = None,
                                u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """MÉDIO-1 (decisão do TL): só admin_lgpd revela razão social, endereço e bairro das empresas SIL do cidadão,
    com motivo no corpo (nunca na URL) e auditoria `revelar_empresa_sil`. Espelha o revelar-cpf."""
    from app.models.camadas import EmpresaSil
    if u.perfil != PERFIL_REVELA_EMPRESA:
        audita(db, u.email, "revelar_empresa_sil_negado", f"cidadao:{cid}", {"perfil": u.perfil}, _ip(req))
        raise HTTPException(403, "Só o perfil admin_lgpd revela dados de empresa")
    motivo = (dados.motivo or "").strip() if dados else ""
    if len(motivo) < get_settings().revelar_motivo_min:
        raise HTTPException(400, "Informe o motivo para revelar os dados da empresa.")
    db.get(CidadaoSistemas, cid) or db.get(Cidadao, cid) or _404()
    empresas = list(db.scalars(select(EmpresaSil).where(EmpresaSil.cidadao_id == cid).order_by(EmpresaSil.ccm)))
    audita(db, u.email, "revelar_empresa_sil", f"cidadao:{cid}",
           {"motivo": motivo[:300], "ccms": [e.ccm for e in empresas]}, _ip(req))
    return {"cidadao_id": cid, "empresas": [_empresa_sil(e, revela=True) for e in empresas],
            "remascarar_em_segundos": get_settings().revelar_cpf_segundos}


@api.get("/gold/cidadaos/{cid}/tributario")
def tributario_do_cidadao(cid: str, req: Request, u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """TR7: imóveis (posse ativa e histórica), lançamentos e dívida ativa ligados ao cidadão (prata tributária).
    Documento de outros possuidores sai mascarado; a consulta é auditada (dado pessoal + fiscal)."""
    from datetime import date as _date

    from app.models.camadas import DividaAtiva, EmpresaSil, Imovel, ImovelPossuidor, Lancamento
    from app.silver.endereco_imovel import endereco_do_imovel, enderecos_por_inscricoes
    acs.exige(db, u, req, "tributario", dominios=["tributario"], alvo=f"cidadao:{cid}", menor=_menor_cid(db, cid))
    db.get(CidadaoSistemas, cid) or db.get(Cidadao, cid) or _404()
    empresas = list(db.scalars(select(EmpresaSil).where(EmpresaSil.cidadao_id == cid).order_by(EmpresaSil.ccm)))
    posses = list(db.scalars(select(ImovelPossuidor).where(ImovelPossuidor.cidadao_id == cid)
                             .order_by(ImovelPossuidor.ativo.desc(), ImovelPossuidor.desde.desc())))
    imoveis = {i.codi: i for i in db.scalars(select(Imovel).where(Imovel.codi.in_([p.codi for p in posses])))} if posses else {}
    # Rua, número e bairro da SIL, numa consulta para todas as posses (atual e anterior).
    chaves_end = [p.codi for p in posses]
    chaves_end += [i.inscricao for i in imoveis.values() if i.inscricao]
    enderecos = enderecos_por_inscricoes(db, chaves_end)
    from app.silver.faixa_lancamento import filtro_publico
    publico = filtro_publico()
    lancs = list(db.scalars(select(Lancamento).where(Lancamento.cidadao_id == cid, publico)
                            .order_by(Lancamento.vencimento.desc().nulls_last()).limit(200)))
    divs = list(db.scalars(select(DividaAtiva).where(DividaAtiva.cidadao_id == cid).order_by(DividaAtiva.ano.desc())))
    hoje = _date.today()
    f = lambda v: None if v is None else float(v)  # noqa: E731
    naturezas = _naturezas_divida(db, {d.natureza for d in divs if d.natureza is not None})
    # origem legível da dívida: imóvel (silver.imoveis) pelo CODI da linha do débito
    insc_div = dict(db.execute(select(Imovel.codi, Imovel.inscricao).where(Imovel.codi.in_({d.codi for d in divs}))).all()) if divs else {}
    # os totais contam TODOS os lançamentos; a lista é que para nos 200 mais recentes
    em_aberto = db.execute(select(Lancamento.valor, Lancamento.vencimento).where(
        Lancamento.cidadao_id == cid, Lancamento.pago.is_(False), publico)).all()
    total_lancs = db.scalar(select(func.count()).select_from(Lancamento).where(Lancamento.cidadao_id == cid, publico)) or 0
    vencido = [x for x in em_aberto if x.vencimento and x.vencimento < hoje]
    ativa = [d for d in divs if d.em_aberto]  # DP-P20: só D/G/P/B com saldo líquido
    from app.gold.procedencia import carimbo, marco_ouro
    datas_imovel = [i.atualizado_em for i in imoveis.values() if getattr(i, "atualizado_em", None)]
    quando_iptu = max(datas_imovel) if datas_imovel else marco_ouro(db, cid, "IPTU")
    audita(db, u.email, "consulta_tributario", f"cidadao:{cid}", {"imoveis": len(imoveis), "lancamentos": len(lancs),
                                                                  "dividas": len(divs), "empresas": len(empresas)}, _ip(req))
    return {
        "cidadao_id": cid,
        "totais": {"imoveis": len({p.codi for p in posses if p.ativo}),
                   "em_aberto": round(sum(f(x.valor) or 0 for x in em_aberto), 2), "parcelas_em_aberto": len(em_aberto),
                   "vencido": round(sum(f(x.valor) or 0 for x in vencido), 2), "parcelas_vencidas": len(vencido),
                   "divida_ativa": round(sum(f(d.saldo) or 0 for d in ativa), 2), "inscricoes_divida": len(ativa),
                   "protestada": any((d.protestos or 0) > 0 for d in ativa), "empresas": len(empresas), "lancamentos": total_lancs},
        "imoveis": [{"codi": p.codi, "inscricao": getattr(imoveis.get(p.codi), "inscricao", None),
                     "numero": getattr(imoveis.get(p.codi), "numero", None),
                     "complemento": getattr(imoveis.get(p.codi), "complemento", None),
                     "cd_bairro": getattr(imoveis.get(p.codi), "cd_bairro", None),
                     "iptu_anual": f(getattr(imoveis.get(p.codi), "iptu_anual", None)),
                     "endereco": endereco_do_imovel(enderecos, p.codi, getattr(imoveis.get(p.codi), "inscricao", None)),
                     "tipo_posse": p.tipo_posse, "desde": p.desde, "ate": p.ate, "ativo": p.ativo} for p in posses],
        "lancamentos": [{"exercicio": x.exercicio, "tributo": x.tributo, "parcela": x.parcela, "codi": x.codi,
                         "vencimento": x.vencimento, "valor": f(x.valor), "valor_pago": f(x.valor_pago),
                         "pagamento": x.pagamento, "pago": x.pago,
                         "situacao": "pago" if x.pago else ("vencido" if x.vencimento and x.vencimento < hoje else "a_vencer")}
                        for x in lancs],
        # DP-P11: `inscrita_em` (data DT_INSCR); `saldo` é o líquido por linha; `em_aberto` segue a regra DP-P20
        "dividas": [{"codi": d.codi, "sequ": d.sequ, "ano": d.ano, "natureza": d.natureza, "natureza_nome": naturezas.get(d.natureza),
                     "inscrita_em": d.inscricao, "origem": _origem_divida(naturezas.get(d.natureza), insc_div[d.codi] or d.codi if d.codi in insc_div else None), "saldo": f(d.saldo), "saldo_bruto": f(d.saldo_bruto),
                     "pago": f(d.pago_conta_corrente), "situacao": d.compo, "em_aberto": bool(d.em_aberto),
                     "valor_origem": f(d.valor_origem), "protestos": d.protestos or 0, "extinta": d.extinta}
                    for d in divs],
        # API SIL: empresas (inscrições municipais) no CPF do cidadão — MEI, autônomo, empresário individual
        # SIL16 + MÉDIO-1: sempre mascarado aqui, para todos os perfis (inclusive admin_lgpd). Em claro só pelo
        # POST .../tributario/revelar-empresas (admin_lgpd, motivo obrigatório, auditoria revelar_empresa_sil).
        "empresas": [_empresa_sil(e, revela=False) for e in empresas],
        "procedencia": {
            "imoveis": carimbo("IPTU", quando_iptu),
            "lancamentos": carimbo("FINANCEIRO", marco_ouro(db, cid, "FINANCEIRO")),
            "dividas": carimbo("DIVIDA", marco_ouro(db, cid, "DIVIDA")),
            "empresas": carimbo("SIL", marco_ouro(db, cid, "SIL")),
        },
    }


@api.get("/gold/cidadaos/{cid}/linha-do-tempo")
def linha_do_tempo(cid: str, req: Request, limite: int = 50, antes: str | None = None, u: Usuario = Depends(usuario_atual),
                   db: Session = Depends(get_db)):
    """SA-F3: eventos do cidadão (todas as áreas), do mais novo para o mais antigo, paginados (`antes`=AAAA-MM-DD)."""
    from datetime import date as _date

    from app.models.camadas import Evento
    sec = acs.exige(db, u, req, "linha_do_tempo", dominios=_dominios_cid(db, cid), alvo=f"cidadao:{cid}",
                    menor=_menor_cid(db, cid))
    db.get(CidadaoSistemas, cid) or db.get(Cidadao, cid) or _404()
    q = select(Evento).where(Evento.cidadao_id == cid)
    if antes:
        try:
            q = q.where(Evento.data < _date.fromisoformat(antes))
        except ValueError:
            raise HTTPException(422, "antes deve ser AAAA-MM-DD") from None
    evs = [e for e in db.scalars(q.order_by(Evento.data.desc(), Evento.id.desc()).limit(max(1, min(limite, 200))))
           if sec.ve(_AREA_DOMINIO.get((e.area or "").lower(), (e.area or "").lower()))]
    from app.gold.procedencia import FONTE_EVENTO, iso, marco_ouro
    marcos: dict[str, object] = {}

    def quando_fonte(fonte: str | None):
        sistema = FONTE_EVENTO.get(fonte or "", fonte or "")
        if sistema not in marcos:
            marcos[sistema] = marco_ouro(db, cid, sistema)
        return marcos[sistema]

    audita(db, u.email, "consulta_linha_do_tempo", f"cidadao:{cid}", {"eventos": len(evs)}, _ip(req))
    return {"cidadao_id": cid, "eventos": [{"data": e.data, "area": e.area, "tipo": e.tipo, "titulo": e.titulo,
                                            "fonte": e.fonte, "atualizado_em": iso(quando_fonte(e.fonte))} for e in evs]}


@api.get("/gold/cidadaos/{cid}/saude")
def saude_do_cidadao(cid: str, req: Request, u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """SA-F5: relacionamento com a Saúde (sem conteúdo clínico): próximos agendamentos, vacinas e últimos atendimentos."""
    from datetime import date as _date

    from app.models.camadas import Agendamento, Atendimento, UnidadeSaude, Vacinacao
    from app.silver.fatos import nomes, rotulo_especialidade
    acs.exige(db, u, req, "saude", dominios=["saude"], alvo=f"cidadao:{cid}")  # clínico: só a Saúde (inclusive menor)
    db.get(CidadaoSistemas, cid) or db.get(Cidadao, cid) or _404()
    uni = {x.codigo: x.nome for x in db.scalars(select(UnidadeSaude))}
    esp = nomes(db)["especialidades"]
    hoje = _date.today()
    ag = list(db.scalars(select(Agendamento).where(Agendamento.cidadao_id == cid, Agendamento.data_consulta >= hoje)
                         .order_by(Agendamento.data_consulta).limit(50)))
    at = list(db.scalars(select(Atendimento).where(Atendimento.cidadao_id == cid).order_by(Atendimento.data.desc().nulls_last()).limit(200)))
    va = list(db.scalars(select(Vacinacao).where(Vacinacao.cidadao_id == cid).order_by(Vacinacao.data.desc().nulls_last()).limit(200)))
    conta = lambda m: db.scalar(select(func.count()).select_from(m).where(m.cidadao_id == cid)) or 0  # noqa: E731
    from app.gold.procedencia import carimbo, marco_ouro
    audita(db, u.email, "consulta_saude", f"cidadao:{cid}", {"agendamentos": len(ag), "atendimentos": len(at)}, _ip(req))
    return {"cidadao_id": cid, "procedencia": carimbo("SAUDE", marco_ouro(db, cid, "SAUDE")),
            "totais": {"atendimentos": conta(Atendimento), "vacinas": conta(Vacinacao)},
            "proximos": [{"data": a.data_consulta, "unidade": uni.get(a.unidade), "especialidade": rotulo_especialidade(a.especialidade, esp),
                          "dias_espera": a.dias_espera} for a in ag],
            "atendimentos": [{"data": a.data, "unidade": uni.get(a.unidade), "especialidade": rotulo_especialidade(a.especialidade, esp)}
                             for a in at],
            "vacinas": [{"data": v.data, "vacina": v.vacina, "dose": v.dose, "unidade": uni.get(v.unidade)} for v in va]}


@api.get("/indicadores")
def indicadores_gestao(series: str | None = None, db: Session = Depends(get_db)):
    """SA-F4: ouro agregado dos painéis (sem pessoa). `series` = lista separada por vírgula (vazio = todas)."""
    from app.models.camadas import Indicador
    q = select(Indicador)
    if series:
        q = q.where(Indicador.serie.in_([x.strip() for x in series.split(",") if x.strip()]))
    from app.gold.procedencia import carimbo, sistema_da_serie
    out: dict[str, list] = {}
    por_serie = {}
    atualizado = None
    for i in db.scalars(q.order_by(Indicador.serie, Indicador.periodo, Indicador.dim)):
        out.setdefault(i.serie, []).append({"periodo": i.periodo, "dim": i.dim, "valor": i.valor})
        por_serie[i.serie] = max(por_serie[i.serie], i.atualizado_em) if i.serie in por_serie else i.atualizado_em
        atualizado = max(atualizado, i.atualizado_em) if atualizado else i.atualizado_em
    procedencia = {s: carimbo(sistema_da_serie(s), em) for s, em in por_serie.items()}
    return {"atualizado_em": atualizado, "series": out, "procedencia": procedencia}


@api.get("/gold/cidadaos/{cid}/acessos")
def acessos_ao_cidadao(cid: str, req: Request, u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """FC4: quem consultou a ficha deste cidadão (auditoria), mais recente primeiro. Só admin e admin_lgpd; a própria
    consulta também fica registrada."""
    if u.perfil not in ("admin", "admin_lgpd"):
        audita(db, u.email, "acesso_negado", req.url.path, {"perfil": u.perfil}, _ip(req))
        raise HTTPException(403, "Perfil sem permissão para esta ação")
    acs.exige(db, u, req, "acessos", dominios=_dominios_cid(db, cid), alvo=f"cidadao:{cid}", menor=_menor_cid(db, cid))
    db.get(CidadaoSistemas, cid) or db.get(Cidadao, cid) or _404()
    ROTULO = {"consulta_ficha": "Abriu a ficha", "consulta_genealogia": "Árvore genealógica", "consulta_tributario": "Impostos e imóveis", "consulta_saude": "Saúde", "consulta_educacao": "Educação", "consulta_cemiterio": "Cemitério", "consulta_cemiterio_titulares": "Titulares da sepultura", "consulta_linha_do_tempo": "Linha do tempo",
              "revelar_cpf": "Revelou o CPF", "revelar_empresa_sil": "Revelou dados de empresa (SIL)", "consulta_acessos": "Lista de acessos", "consulta_vinculos": "Vínculos"}
    regs = list(db.scalars(select(Auditoria).where(Auditoria.alvo == f"cidadao:{cid}")
                           .order_by(Auditoria.id.desc()).limit(50)))
    audita(db, u.email, "consulta_acessos", f"cidadao:{cid}", {"listados": len(regs)}, _ip(req))
    return {"cidadao_id": cid, "acessos": [{"usuario": a.usuario, "acao": a.acao, "o_que": ROTULO.get(a.acao, a.acao),
                                            "quando": a.criado_em} for a in regs]}


@api.get("/vinculos/{no_id}", dependencies=[Depends(dom("tributario"))])
def explorar_vinculos(no_id: str, req: Request, motivo: str = "", processo: str = "", nivel: int = 0,
                      u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """VN1–VN4: vizinhos diretos de um nó (pessoa, imóvel ou possuidor). Só admin e admin_lgpd; motivo obrigatório;
    até NIVEL_MAXIMO níveis a partir do ponto de partida; cada abertura auditada (alvo = cidadão quando é pessoa)."""
    from app.services import vinculos as vn
    if u.perfil not in ("admin", "admin_lgpd"):
        audita(db, u.email, "acesso_negado", req.url.path, {"perfil": u.perfil}, _ip(req))
        raise HTTPException(403, "Perfil sem permissão para esta ação")
    if len(motivo.strip()) < get_settings().revelar_motivo_min:
        raise HTTPException(422, f"Informe o motivo da consulta (mínimo de {get_settings().revelar_motivo_min} caracteres).")
    if nivel > vn.NIVEL_MAXIMO:
        raise HTTPException(422, f"Limite de {vn.NIVEL_MAXIMO} níveis a partir do ponto de partida.")
    try:
        r = vn.explorar(db, no_id, revela_empresa=u.perfil == PERFIL_REVELA_EMPRESA)
    except vn.NoInvalido:
        _404()
    alvo = f"cidadao:{r['no']['cidadao_id']}" if r["no"]["cidadao_id"] else f"vinculo:{r['no']['id']}"
    audita(db, u.email, "consulta_vinculos", alvo, {"no": r["no"]["id"], "nivel": nivel, "motivo": motivo.strip()[:300],
                                                    "processo": processo.strip()[:60], "vizinhos": len(r["vizinhos"])}, _ip(req))
    return {**r, "nivel": nivel, "nivel_maximo": vn.NIVEL_MAXIMO}


@api.get("/politicas")
def politicas_dados(db: Session = Depends(get_db)):
    """PL1: políticas de dados (configuração versionada no código) e a última execução da retenção."""
    from app.catalogo import politicas_dados as pd
    from app.services import retencao
    s = get_settings()
    ult = db.scalar(select(Execucao).where(Execucao.tipo == retencao.TIPO).order_by(Execucao.id.desc()).limit(1))
    regras = [{**r, "texto": r["texto"].format(bronze_dias=s.retencao_bronze_versoes_dias)} for r in pd.REGRAS]
    return {"regras": regras, "conjuntos": pd.CONJUNTOS, "areas": pd.AREAS, "perfis": pd.PERFIS,
            "retencao": {"bronze_versoes_dias": s.retencao_bronze_versoes_dias, "logs_dias": s.retencao_logs_dias,
                         "ultima": None if ult is None else {"status": ult.status, "iniciado_em": ult.iniciado_em,
                                                             "mensagem": ult.mensagem, "apagados": ult.lidos}}}


@api.post("/politicas/retencao/executar")
def politicas_retencao_executar(req: Request, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """PL2: executa a retenção agora (admin, auditado). Só apaga versões antigas da bronze e logs técnicos."""
    from app.services import retencao
    ex = retencao.executar(db, u.email)
    return {"status": ex.status, "mensagem": ex.mensagem, "apagados": ex.lidos}


@api.get("/gold/cidadaos/{cid}/sistemas")
def sistemas_do_cidadao(cid: str, req: Request, u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    a = acs.exige(db, u, req, "sistemas", dominios=_dominios_cid(db, cid), alvo=f"cidadao:{cid}", menor=_menor_cid(db, cid))
    c = db.get(CidadaoSistemas, cid) or _404()
    # Com a regra ligada, a lista de sistemas (que revela presença em outras áreas) só para o prefeito.
    return {"cidadao_id": cid, "sistemas": c.sistemas if a.dominios is None else [],
            "dominios": [d for d in (c.dominios or []) if a.ve(d)]}


@api.post("/cidadaos/{cid}/revelar-cpf")
def revelar(cid: str, req: Request, dados: RevelarIn | None = None, u: Usuario = Depends(usuario_atual),
            db: Session = Depends(get_db)):
    if u.perfil not in get_settings().perfis_reveal:
        audita(db, u.email, "revelar_cpf_negado", f"cidadao:{cid}", ip=_ip(req))
        raise HTTPException(403, "Perfil sem permissão para revelar CPF")
    motivo = (dados.motivo or "").strip() if dados else ""
    if len(motivo) < get_settings().revelar_motivo_min:
        # PR-06 (TL 29/10): admin_lgpd revela por função, sem vínculo; tentativa sem motivo também é auditada (sem PII)
        audita(db, u.email, "revelar_cpf_negado", f"cidadao:{cid}", {"razao": "motivo_invalido"}, _ip(req))
        raise HTTPException(400, "Informe o motivo para revelar o CPF.")
    cpf = _cpfs(db, [cid]).get(cid)
    if cpf is None:
        _404()
    audita(db, u.email, "revelar_cpf", f"cidadao:{cid}", {"motivo": motivo}, _ip(req))
    return {"cidadao_id": cid, "cpf": cpf, "remascarar_em_segundos": get_settings().revelar_cpf_segundos}


MOTIVOS_OBITO = ("obito_revisao", "obito_ambiguo")
PERFIL_CONFIRMA_OBITO = "admin_lgpd"  # decisão do TL: fixo


@api.post("/silver/pendencias/{pid}/confirmar-obito", dependencies=[Depends(acs.dom_ou_lgpd("qualidade_dados"))])
def confirmar_obito(pid: int, dados: ConfirmaObitoIn, req: Request, u: Usuario = Depends(usuario_atual),
                    db: Session = Depends(get_db)):
    """CM7: só o admin_lgpd confirma; motivo obrigatório; auditado. Nenhum candidato vem pré-selecionado."""
    if u.perfil != PERFIL_CONFIRMA_OBITO:
        audita(db, u.email, "confirmar_obito_negado", f"pendencia:{pid}", ip=_ip(req))
        raise HTTPException(403, "Só o perfil admin_lgpd confirma óbito")
    motivo = (dados.motivo or "").strip()
    if len(motivo) < get_settings().revelar_motivo_min:
        raise HTTPException(400, "Informe o motivo para confirmar o óbito.")
    p = db.get(CorrelacaoPendente, pid) or _404()
    if p.motivo not in MOTIVOS_OBITO:
        raise HTTPException(422, "Pendência não é de óbito com candidato")
    if dados.cidadao_id not in (p.candidatos or []):
        raise HTTPException(422, "Cidadão não está entre os candidatos")
    db.add(ConfirmacaoObito(sistema=p.sistema, tabela=p.tabela, chave_origem=p.chave_origem, cidadao_id=dados.cidadao_id,
                            usuario=u.email, motivo=motivo))
    audita(db, u.email, "confirmar_obito", f"cidadao:{dados.cidadao_id}",
           {"motivo": motivo, "origem": f"{p.sistema}.{p.tabela}:{p.chave_origem}"}, _ip(req), commit=False)
    db.flush()
    processamento.reconstruir(db)
    visao.reconstruir(db)
    db.commit()
    return {"cidadao_id": dados.cidadao_id, "falecido": True}


# ---------- Usuários e auditoria (somente leitura) ----------
@api.post("/usuarios", status_code=201)
def cria_usuario(dados: UsuarioIn, req: Request, u: Usuario = Depends(ADMIN), db: Session = Depends(get_db)):
    novo = Usuario(email=dados.email.lower(), nome=dados.nome, perfil=dados.perfil, senha_hash=hash_senha(dados.senha))
    db.add(novo)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(422, "Usuário já existe") from None
    audita(db, u.email, "criar_usuario", f"usuario:{novo.email}", {"perfil": novo.perfil}, _ip(req))
    return {"email": novo.email, "perfil": novo.perfil}


@api.get("/auditoria")
def auditoria(limite: int = 100, u: Usuario = Depends(ADMIN), db: Session = Depends(get_db)):
    return [{"id": a.id, "usuario": a.usuario, "acao": a.acao, "alvo": a.alvo, "detalhe": a.detalhe, "criado_em": a.criado_em}
            for a in db.scalars(select(Auditoria).order_by(Auditoria.id.desc()).limit(min(limite, 500)))]





# ---------- Painel de progresso por fonte (PP1–PP11) ----------
@api.get("/fontes/progresso")
def fontes_progresso(db: Session = Depends(get_db)):
    """PP1–PP11: status, lote X de ~Y, tabelas, tempo, último sinal e motivo por fonte. Só lê o controle (nunca a
    origem); qualquer perfil que vê a tela de fontes (PP9); só números agregados e reason codes traduzidos."""
    from app.services import progresso
    return progresso.painel(db)


# ---------- Agenda das cargas (AG1–AG6) ----------
@api.get("/agenda")
def agenda_estado(db: Session = Depends(get_db)):
    """Agendamentos, próxima execução, última carga e histórico das últimas 24 h (qualquer perfil autenticado)."""
    try:
        return ag.estado(db)
    except ag.AgendaInvalida as exc:
        raise HTTPException(500, str(exc)) from None


@api.put("/agenda/{conector}")
def agenda_alterar(conector: str, dados: AgendaIn, req: Request, u: Usuario = Depends(admin_auditado),
                   db: Session = Depends(get_db)):
    try:
        ag.atualizar(db, conector, u.email, **dados.model_dump())
    except LookupError:
        _404()
    except ag.AgendaInvalida as exc:
        raise HTTPException(422, str(exc)) from None
    except ag.AgendaTravada:  # B1: motivo e mensagem fixos (nada de str(exc))
        audita(db, u.email, "agenda_alterada_recusada", f"agendamento:{conector}",
               {"motivo": ag.MOTIVO_SIL_TRAVADA, "conector": conector}, _ip(req))
        raise HTTPException(409, ag.MSG_SIL_TRAVADA) from None
    return ag.estado(db)


@api.post("/agenda/{conector}/executar-agora", status_code=202)
def agenda_executar_agora(conector: str, req: Request, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """AG6: o próximo ciclo da agenda (até AGENDA_INTERVALO_S) roda o conector, mesmo fora do horário e da janela."""
    from app.models.controle import Agendamento
    item = db.scalar(select(Agendamento).where(Agendamento.conector == conector))
    if item is None:  # #33 B1: conector inexistente dá 404 antes da agenda; nome da URL não vai para a auditoria
        _404()
    if not get_settings().agenda_habilitada:  # #32: desliga geral também recusa e fica na auditoria
        audita(db, u.email, "agenda_executar_agora_recusada", f"agendamento:{item.conector}",
               {"motivo": "agenda_desligada", "conector": item.conector}, _ip(req))
        raise HTTPException(409, "A agenda está desligada neste ambiente (AGENDA_HABILITADA).")
    if not item.ativo:  # QA main 3094209: agendamento desligado (ex.: sil, 0015) não roda por "Executar agora"
        audita(db, u.email, "agenda_executar_agora_recusada", f"agendamento:{conector}", {"motivo": "desligado", "conector": conector},
               _ip(req))
        raise HTTPException(409, f"O agendamento de {conector} está desligado. Ligue o agendamento antes de "
                                 "executar agora.")
    if conector in (ag.EDUCACAO, ag.AUDESP, ag.RH_PORTAL, ag.CUBOS, ag.ANS):  # trava de concorrência (educação: também amostra e janela)
        recusa = {ag.EDUCACAO: ag.educacao_recusa, ag.AUDESP: ag.audesp_recusa, ag.RH_PORTAL: ag.rh_recusa, ag.CUBOS: ag.cubos_recusa, ag.ANS: ag.ans_recusa}[conector](db)
        if recusa:
            audita(db, u.email, "agenda_executar_agora_recusada", f"agendamento:{conector}",
                   {"motivo": recusa[0], "conector": conector}, _ip(req))
            raise HTTPException(409, recusa[1])
    try:
        ag.forcar(db, conector, u.email)
    except LookupError:
        _404()
    except ag.AgendaDesligada:  # #33 B2: desligado em paralelo entre a checagem acima e a gravação
        audita(db, u.email, "agenda_executar_agora_recusada", f"agendamento:{conector}",
               {"motivo": "desligado", "conector": conector}, _ip(req))
        raise HTTPException(409, f"O agendamento de {conector} está desligado. Ligue o agendamento antes de "
                                 "executar agora.") from None
    return ag.estado(db)


# ---------- AUDESP (TCE-SP): AU1 ----------
AUDESP_MAX_UPLOAD = 110 * 1024 * 1024


@api.get("/audesp/arquivos")
def audesp_arquivos(u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Tela do AUDESP: arquivos carregados por tipo e ano (linhas, último mês, publicação no TCE), anos configurados e a
    carga em andamento ou a última. Só metadados."""
    from app.services import carga_audesp as ca
    return ca.estado(db)


@api.post("/audesp/carregar", status_code=202)
def audesp_carregar(req: Request, dados: dict | None = None, u: Usuario = Depends(admin_auditado),
                    db: Session = Depends(get_db)):
    """"Carregar agora" (admin): confere o portal do TCE e carrega o que mudou, em background, sem depender da agenda.
    `{"forcar": true}` baixa de novo mesmo com a data do TCE igual (o conteúdo idêntico continua sendo pulado)."""
    from app.services import carga_audesp as ca
    forcar = bool((dados or {}).get("forcar") is True)
    try:
        ex = ca.iniciar_em_fundo(db, u.email, forcar=forcar)
    except ca.CargaRecusada as exc:
        raise HTTPException(409, str(exc)) from None
    audita(db, u.email, "audesp_carregar", f"execucao:{ex.id}", {"forcar": forcar}, _ip(req))
    return ca.estado(db)


@api.post("/audesp/arquivo")
async def audesp_upload(req: Request, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """Plano B (AU1): o admin envia o zip do TCE ou o CSV no corpo (application/zip ou text/csv). O tipo vem do cabeçalho;
    arquivo fora do contrato é recusado sem carregar nada. Auditado só com o resultado (nunca o conteúdo)."""
    from app.services import carga_audesp as ca
    tamanho = req.headers.get("content-length")
    if tamanho and tamanho.isdigit() and int(tamanho) > AUDESP_MAX_UPLOAD:
        raise HTTPException(413, "Arquivo grande demais (limite de 110 MB).")
    conteudo = await req.body()
    if not conteudo:
        raise HTTPException(400, "Envie o arquivo do AUDESP no corpo da requisição.")
    if len(conteudo) > AUDESP_MAX_UPLOAD:
        raise HTTPException(413, "Arquivo grande demais (limite de 110 MB).")
    try:
        ex = ca.carrega_upload(db, u.email, conteudo)
    except ca.CargaRecusada as exc:
        raise HTTPException(409, str(exc)) from None
    audita(db, u.email, "audesp_upload", f"execucao:{ex.id}", {"status": ex.status}, _ip(req))
    if ex.status != "sucesso":
        raise HTTPException(422, ex.mensagem or "Arquivo do AUDESP recusado.")
    return {"execucao_id": ex.id, "status": ex.status, "mensagem": ex.mensagem}


@api.get("/financas/painel")
def financas_painel(ano: int | None = None, mes_ate: int | None = None, orgao: str | None = None, funcao: str | None = None,
                    fonte: str | None = None, u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Painel Finanças (AUDESP): receita, despesa por fase, função, natureza, fonte, modalidade, fornecedores PJ e
    restos a pagos, do ano até o mês escolhido e o mesmo período do ano anterior. Só agregados (PF só somado)."""
    from app.gold.procedencia import carimbo
    from app.services import painel_financas as pf
    r = pf.painel(db, ano, mes_ate, pf.filtro_valido(orgao), pf.filtro_valido(funcao), pf.filtro_valido(fonte))
    r["procedencia"] = carimbo("AUDESP", (r.get("disponivel") or {}).get("carregado_em"))
    return r


# ---------- IEG-M (TCE-SP) ----------
IEGM_MAX_UPLOAD = 2 * 1024 * 1024


@api.get("/iegm/painel")
def iegm_painel(u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """IEG-M de Franca: faixa de cada índice por ano base, distribuição do estado e posição no último ano."""
    from app.gold.procedencia import carimbo
    from app.services import iegm
    r = iegm.painel(db)
    r["procedencia"] = carimbo("IEGM", r.get("carregado_em"))
    return r


@api.get("/iegm/estado")
def iegm_estado(u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Tela Conectores: anos do IEG-M carregados e a última importação."""
    from app.services import iegm
    return iegm.estado_carga(db)


@api.post("/iegm/arquivo")
async def iegm_upload(req: Request, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """Importação anual do IEG-M (admin): CSV no corpo, no formato de app/services/iegm.py. Inválido = nada gravado."""
    from app.services import iegm
    conteudo = await req.body()
    if not conteudo:
        raise HTTPException(400, "Envie o arquivo do IEG-M no corpo da requisição.")
    if len(conteudo) > IEGM_MAX_UPLOAD:
        raise HTTPException(413, "Arquivo grande demais (limite de 2 MB).")
    ex = iegm.importa(db, u.email, conteudo)
    audita(db, u.email, "iegm_upload", f"execucao:{ex.id}", {"status": ex.status}, _ip(req))
    if ex.status != "sucesso":
        raise HTTPException(422, ex.mensagem or "Arquivo do IEG-M recusado.")
    return {"execucao_id": ex.id, "status": ex.status, "mensagem": ex.mensagem}


# ---------- Dicionário da natureza da dívida (CSV) ----------
@api.get("/divida/natureza/estado")
def natureza_estado(u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Tela Conectores: naturezas carregadas, as mais usadas e os códigos em uso sem nome."""
    from app.services import natureza_divida
    return natureza_divida.estado(db)


@api.post("/divida/natureza/arquivo")
async def natureza_upload(req: Request, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """Dicionário exportado pelo DBA (admin): CSV com COD_NATU e DESCRICAO. Inválido = nada gravado."""
    from app.services import natureza_divida
    conteudo = await req.body()
    if not conteudo:
        raise HTTPException(400, "Envie o arquivo das naturezas no corpo da requisição.")
    if len(conteudo) > IEGM_MAX_UPLOAD:
        raise HTTPException(413, "Arquivo grande demais (limite de 2 MB).")
    ex = natureza_divida.importa(db, u.email, conteudo)
    audita(db, u.email, "natureza_divida_upload", f"execucao:{ex.id}", {"status": ex.status}, _ip(req))
    if ex.status != "sucesso":
        raise HTTPException(422, ex.mensagem or "Arquivo das naturezas recusado.")
    return {"execucao_id": ex.id, "status": ex.status, "mensagem": ex.mensagem}


# ---------- RH pelo Portal da Transparência: RH1 e RH2 ----------
@api.get("/rh/estado")
def rh_estado(u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Tela Conectores: meses de RH carregados e a carga em andamento ou a última. Só contagens."""
    from app.services import carga_rh as cr
    return cr.estado(db)


@api.post("/rh/carregar", status_code=202)
def rh_carregar(req: Request, dados: dict | None = None, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """"Carregar agora" (admin): baixa do portal os meses que faltam, em background, sem depender da agenda."""
    from app.services import carga_rh as cr
    forcar = (dados or {}).get("forcar") is True
    try:
        ex = cr.iniciar_em_fundo(db, u.email, forcar=forcar)
    except cr.CargaRecusada as exc:
        raise HTTPException(409, str(exc)) from None
    audita(db, u.email, "rh_carregar", f"execucao:{ex.id}", {"forcar": forcar}, _ip(req))
    return cr.estado(db)


@api.get("/rh/painel")
def rh_painel(ano: int | None = None, mes: int | None = None, secretaria: str | None = None, grupo: str | None = None,
              u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Painel de RH: só agregados, com supressão de grupos com menos de 5 servidores. Nenhuma linha por pessoa."""
    from app.gold.procedencia import carimbo
    from app.services import painel_rh as pr
    r = pr.painel(db, ano, mes, (secretaria or "").strip()[:80] or None, grupo)
    r["procedencia"] = carimbo("PORTAL_RH", (r.get("disponivel") or {}).get("carregado_em"))
    return r


# ---------- Cobertura de planos de saúde (ANS e IBGE) ----------
@api.get("/cobertura/estado")
def cobertura_estado(u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Tela Conectores: meses da ANS carregados e a carga em andamento ou a última."""
    from app.services import carga_ans
    return carga_ans.estado(db)


@api.post("/cobertura/carregar", status_code=202)
def cobertura_carregar(req: Request, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """"Carregar agora" (admin): baixa da ANS os meses que faltam, em background."""
    from app.services import carga_ans
    try:
        ex = carga_ans.iniciar_em_fundo(db, u.email)
    except carga_ans.CargaRecusada as exc:
        raise HTTPException(409, str(exc)) from None
    audita(db, u.email, "cobertura_carregar", f"execucao:{ex.id}", None, _ip(req))
    return carga_ans.estado(db)


@api.get("/cobertura/painel")
def cobertura_painel(u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Cobertura de planos em Franca. Só agregados; a estimativa por bairro vem rotulada."""
    from app.gold.procedencia import carimbo
    from app.services import painel_cobertura
    r = painel_cobertura.painel(db)
    r["procedencia"] = carimbo("ANS", r.get("carregado_em"))
    return r


# ---------- Cubos e cruzamentos: CB1 a CB3 ----------
@api.get("/cubos")
def cubos_estado(u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Catálogo dos cubos (dimensões e medidas), tabelas calculadas e o recálculo em andamento ou o último."""
    from app.gold import cubos, cubos_consulta
    return {"catalogo": cubos_consulta.catalogo(), **cubos.estado(db)}


@api.post("/cubos/recalcular", status_code=202)
def cubos_recalcular(req: Request, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """Recalcula os cubos em background (admin), sem depender da agenda."""
    from app.gold import cubos
    try:
        ex = cubos.iniciar_em_fundo(db, u.email)
    except cubos.CalculoRecusado as exc:
        raise HTTPException(409, str(exc)) from None
    audita(db, u.email, "cubos_recalcular", f"execucao:{ex.id}", None, _ip(req))
    return cubos.estado(db)


@api.get("/cubos/{cubo}")
def cubo_consulta(cubo: str, req: Request, agrupar: str = "", medidas: str = "", mes_ate: int | None = Query(None, ge=1, le=13), u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Consulta a um cubo: `agrupar` e `medidas` separados por vírgula e `f_<dimensão>=valor` para filtrar. Lista fechada;
    grupo com menos de 5 pessoas não sai."""
    from app.gold import cubos_consulta as cc_
    filtros = {k[2:]: v for k, v in req.query_params.items() if k.startswith("f_")}
    separa = lambda x: [i.strip() for i in x.split(",") if i.strip()]  # noqa: E731
    try:
        return cc_.consulta(db, cubo, separa(agrupar), separa(medidas) or None, filtros, mes_ate)
    except cc_.ConsultaInvalida as exc:
        raise HTTPException(422, str(exc)) from None


@api.get("/cruzamentos")
def cruzamentos(u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Matriz por bairro, destaques, correlações e cruzamentos da cidade. Só agregados."""
    from app.gold import cruzamentos as cz
    from app.gold.procedencia import carimbo
    r = cz.tudo(db)
    quando = r.get("gerado_em")
    return {**r, "procedencia": [carimbo(s, quando) for s in (
        "SAUDE", "IPTU", "FINANCEIRO", "DIVIDA", "EDUCACAO", "AUDESP", "PORTAL_RH", "SIL")]}


# ---------- Educação (FRA_GestaoEscolar + FRA_CoreSSO): GE4, GE9 e GE11 ----------
PERFIL_REVELA_EDUCACAO = "admin_lgpd"


def _menor(nasc, hoje=None) -> bool:
    from datetime import date as _date
    if nasc is None:
        return True  # sem nascimento: trata como menor (mais restritivo)
    h = hoje or _date.today()
    return (h.year - nasc.year - ((h.month, h.day) < (nasc.month, nasc.day))) < 18


def _educacao(db: Session, cid: str, *, revela: bool) -> list[dict]:
    """GE4: aluno menor sai com nome, CPF, endereço e responsáveis mascarados, salvo `revela` (admin_lgpd + motivo).
    GE9: situação 1 = ativo; situação 3 = exclusão lógica, fora da ficha (aluno e matrícula); qualquer outra
    situação = inativo, visível como histórico e marcado `inativo`. Só a matrícula com situação 1 é a atual."""
    from app.identity.nome import mascara_nome, mascara_texto
    from app.models.camadas import EscolaAluno, EscolaMatricula, EscolaResponsavel
    out = []
    for a in db.scalars(select(EscolaAluno).where(EscolaAluno.cidadao_id == cid, EscolaAluno.status_vinculo == "vinculado",
                                                  EscolaAluno.excluido.is_(False))
                        .order_by(EscolaAluno.alu_id)):
        claro = revela or not _menor(a.data_nascimento)
        mats = list(db.scalars(select(EscolaMatricula).where(EscolaMatricula.alu_id == a.alu_id,
                                                             EscolaMatricula.excluida.is_(False))
                               .order_by(EscolaMatricula.mtu_id.desc())))
        resps = list(db.scalars(select(EscolaResponsavel).where(EscolaResponsavel.alu_id == a.alu_id,
                                                                EscolaResponsavel.excluido.is_(False))
                                .order_by(EscolaResponsavel.alr_id)))
        m = lambda x: {"escola": x.escola, "escola_inep": x.escola_inep, "unidade": x.unidade,  # noqa: E731
                       "unidade_excluida": bool(x.unidade_excluida), "turma": x.turma, "situacao": x.situacao,
                       "inativa": not x.atual, "excluida": x.excluida, "data_alteracao": x.data_alteracao}
        out.append({
            "menor": _menor(a.data_nascimento), "mascarado": not claro,
            "nome": a.nome if claro else mascara_nome(a.nome),
            "cpf": (a.cpf if revela else mascara(a.cpf)),
            "data_nascimento": a.data_nascimento if claro else None,
            "endereco": {"logradouro": mascara_texto(a.logradouro, claro), "numero": mascara_texto(a.numero, claro),
                         "bairro": mascara_texto(a.bairro, claro), "cep": mascara_texto(a.cep, claro)},
            "responsaveis": [{"tipo": r.tipo, "nome": r.nome if claro else mascara_nome(r.nome),
                              "cpf": r.cpf if revela else mascara(r.cpf), "principal": r.principal} for r in resps],
            "excluido": a.excluido, "situacao": a.situacao,
            "inativo": a.situacao != 1,
            "matricula_atual": next((m(x) for x in mats if x.atual), None),
            "historico": [m(x) for x in mats],
        })
    return out


@api.get("/gold/cidadaos/{cid}/educacao")
def educacao_do_cidadao(cid: str, req: Request, u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    sec = acs.exige(db, u, req, "educacao", dominios=["educacao"], alvo=f"cidadao:{cid}", revelou_cpf=acs.rbac_ativo())
    db.get(CidadaoSistemas, cid) or db.get(Cidadao, cid) or _404()
    # R1 (TL 29/10): com vínculo vigente à Educação, tudo sai sem máscara, inclusive o CPF completo (auditado).
    from app.gold.procedencia import carimbo
    from app.models.camadas import EscolaAluno
    alunos = _educacao(db, cid, revela=sec.sem_mascara)
    quando = db.scalar(select(func.max(EscolaAluno.atualizado_em)).where(EscolaAluno.cidadao_id == cid))
    audita(db, u.email, "consulta_educacao", f"cidadao:{cid}", {"alunos": len(alunos)}, _ip(req))
    return {"cidadao_id": cid, "alunos": alunos, "procedencia": carimbo("EDUCACAO", quando)}


@api.post("/gold/cidadaos/{cid}/educacao/revelar")
def educacao_revelar(cid: str, req: Request, dados: RevelarIn | None = None, u: Usuario = Depends(usuario_atual),
                     db: Session = Depends(get_db)):
    """GE4: só admin_lgpd revela dados de aluno menor, com motivo no corpo (nunca na URL) e auditoria."""
    if u.perfil != PERFIL_REVELA_EDUCACAO:
        audita(db, u.email, "revelar_educacao_negado", f"cidadao:{cid}", {"perfil": u.perfil}, _ip(req))
        raise HTTPException(403, "Só o perfil admin_lgpd revela dados de aluno")
    motivo = (dados.motivo or "").strip() if dados else ""
    if len(motivo) < get_settings().revelar_motivo_min:
        # B2: tentativa sem motivo também fica na auditoria (sem PII: nem o motivo digitado)
        audita(db, u.email, "revelar_educacao_negado", f"cidadao:{cid}",
               {"perfil": u.perfil, "razao": "motivo_invalido"}, _ip(req))
        raise HTTPException(400, "Informe o motivo para revelar os dados do aluno.")
    db.get(CidadaoSistemas, cid) or db.get(Cidadao, cid) or _404()
    alunos = _educacao(db, cid, revela=True)
    audita(db, u.email, "revelar_educacao", f"cidadao:{cid}", {"motivo": motivo[:300], "alunos": len(alunos)}, _ip(req))
    return {"cidadao_id": cid, "alunos": alunos, "remascarar_em_segundos": get_settings().revelar_cpf_segundos}


@api.get("/educacao/releitura-deploy", dependencies=[Depends(ADMIN)])
def releitura_deploy_status(db: Session = Depends(get_db)):
    """Marcadores da releitura de uso único no boot (SIGPMF_RELEITURA_FONTE): fonte, token, status e código fixo."""
    from app.models.controle import AcaoUnica
    from app.services import releitura_deploy as rd
    ms = db.scalars(select(AcaoUnica).where(AcaoUnica.acao == rd.ACAO).order_by(AcaoUnica.id.desc()).limit(50))
    return [{"fonte": m.fonte, "token": m.token, "status": m.status, "codigo": m.codigo, "execucao_id": m.execucao_id,
             "tentativas": m.tentativas, "atualizado_em": m.atualizado_em} for m in ms]


@api.post("/educacao/conector/cancelar", dependencies=[Depends(ADMIN)])
def gestaoescolar_cancelar(req: Request, u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Pede o cancelamento da carga completa em andamento; ela para no fim do lote atual (nada é apagado)."""
    from app.services import carga_gestaoescolar as cge
    try:
        ex = cge.solicita_cancelamento(db)
    except cge.CargaRecusada as exc:
        motivo = cge.mensagem_segura(exc)
        audita(db, u.email, "gestaoescolar_cancelar_negado", "conector:gestaoescolar:completa", {"motivo": motivo}, _ip(req))
        raise HTTPException(409, motivo) from None
    audita(db, u.email, "gestaoescolar_cancelar", f"execucao:{ex.id}",
           {"status": ex.status, "ja_solicitado": ex.ja_solicitado}, _ip(req))
    return {"execucao_id": ex.id, "cancelamento_solicitado": True, "ja_solicitado": ex.ja_solicitado}


@api.post("/educacao/conector/execucoes/{eid:int}/marcar-falha", dependencies=[Depends(ADMIN)])
def gestaoescolar_marcar_falha(eid: int, req: Request, u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """Execução órfã: em_andamento e sem batida há mais de SIGPMF_EDUCACAO_ORFA_MIN min vira `falha` (UPDATE atômico)."""
    from app.services import carga_gestaoescolar as cge
    minutos = get_settings().ge_orfa_min
    if not cge.marca_falha_orfa(db, eid):
        ex = db.get(Execucao, eid)
        if ex is None or ex.tipo != cge.TIPO_COMPLETA:
            _404()
        motivo = "nao_em_andamento" if ex.status != "em_andamento" else "batida_recente"
        audita(db, u.email, "gestaoescolar_marcar_falha_negado", f"execucao:{eid}", {"motivo": motivo}, _ip(req))
        raise HTTPException(409, "Esta execução não está em andamento." if motivo == "nao_em_andamento"
                            else cge.BATIDA_RECENTE.format(min=minutos))
    audita(db, u.email, "gestaoescolar_marcar_falha", f"execucao:{eid}", {"orfa_min": minutos}, _ip(req))
    return {"execucao_id": eid, "status": "falha"}


@api.post("/educacao/conector/{modo}", dependencies=[Depends(ADMIN)])
def gestaoescolar_executar(modo: str, req: Request, u: Usuario = Depends(usuario_atual), db: Session = Depends(get_db)):
    """GE3/GE11: amostra (até 50 linhas por tabela), carga completa ou incremental (janela noturna, teto de lotes,
    checkpoint). IN6: a completa só roda por aqui (ADMIN, auditada); a agenda roda a incremental."""
    from app.connectors.gestaoescolar.consultas import ConfigGE, LeitorGE
    from app.services import carga_gestaoescolar as cge
    if modo not in ("amostra", "completa", "incremental"):
        _404()
    # CT26 R1: agenda da educação com ativo=false -> 409 antes de tudo (sem execução, sem ler a origem, forcar intacto)
    _recusa_pausada(db, u, req, "educacao", "amostra" if modo == "amostra" else "completa", "gestaoescolar_negado")
    cfg = ConfigGE.do_ambiente(get_settings())
    janela_ignorada = fora_da_janela = False
    try:
        cfg.valida()
        if modo in ("completa", "incremental"):
            if not cge.amostra_ok(db):
                raise cge.CargaRecusada(cge.SEM_AMOSTRA, "sem_amostra")
            if cge.completa_em_andamento(db):
                raise cge.CargaRecusada(cge.EM_ANDAMENTO, "em_andamento")
            janela_ignorada = cge.checa_janela(datetime.now(UTC))
            fora_da_janela = not cge.dentro_da_janela(datetime.now(UTC))[0]
    except (PermissionError, cge.CargaRecusada) as exc:
        motivo = cge.mensagem_segura(exc)  # nunca str(exc): pode trazer usuário/senha
        audita(db, u.email, "gestaoescolar_negado", f"conector:gestaoescolar:{modo}", {"motivo": motivo}, _ip(req))
        raise HTTPException(409, motivo) from None
    try:
        with LeitorGE(cfg) as leitor:
            if modo == "amostra":
                ex = cge.amostra(db, leitor, cfg, u.email)
            elif modo == "incremental":
                ex = cge.incremental(db, leitor, cfg, u.email)
            else:
                ex = cge.completa(db, leitor, cfg, u.email)
    except cge.CargaRecusada as exc:  # corrida: trava/índice único (0025) recusou a segunda carga
        motivo = cge.mensagem_segura(exc)  # nunca str(exc): pode trazer usuário/senha
        audita(db, u.email, "gestaoescolar_negado", f"conector:gestaoescolar:{modo}", {"motivo": motivo}, _ip(req))
        raise HTTPException(409, motivo) from None
    detalhe = {"status": ex.status, "lidos": ex.lidos}
    if modo != "amostra":
        detalhe["janela_ignorada"], detalhe["fora_da_janela"] = janela_ignorada, fora_da_janela
    audita(db, u.email, f"gestaoescolar_{modo}", f"execucao:{ex.id}", detalhe, _ip(req))
    return {"execucao_id": ex.id, "status": ex.status, "mensagem": ex.mensagem, "lidos": ex.lidos, "lotes": ex.lotes}


# ---------- Tela de Conectores e Cargas (PR-B: CT5–CT12, CT16–CT22) ----------
@api.get("/cargas/andamento")
def cargas_andamento(db: Session = Depends(get_db)):
    """Status, etapa, subetapa, contador, último sinal, histórico (30) e log (10 subetapas) por fonte.
    Só lê o Postgres (controle), nunca a origem; só contagens e nomes de etapa/tabela (CT12/CT19)."""
    from app.services import andamento
    return andamento.tela(db)


# ---------- Upload do CSV de imóveis da SIL (só admin) ----------
@api.post("/cargas/sil/imoveis", status_code=202)
async def sil_imoveis_upload(req: Request, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """CSV do cadastro físico (multipart, campo arquivo). Só admin. A carga roda em background, com o usuário logado."""
    from app.services import carga_sil_imoveis as ic
    from app.services import upload_sil_imoveis as up
    caminho = up.novo_temporario()
    entregue = False
    try:
        await up.salvar_request(req, caminho)
        with caminho.open(encoding="latin-1", newline="") as stream:
            ic.validar_cabecalho(stream)
        ex = ic.abrir_execucao(db, u.email)
        audita(db, u.email, "sil_imoveis_upload", f"execucao:{ex.id}", {"status": "em_andamento"}, _ip(req))
        ic.disparar_arquivo(str(caminho), ex.id, u.email)
        entregue = True
        return {"id": ex.id, "status": ex.status, "situacao": "em_andamento", "total": 0}
    except up.ExcedeuLimite:
        raise HTTPException(413, up.mensagem_grande()) from None
    except up.EnvioInvalido as exc:
        raise HTTPException(400, str(exc)) from None
    except ic.ArquivoInvalido as exc:
        raise HTTPException(400, f"Arquivo inválido: {exc}") from None
    finally:
        if not entregue:
            caminho.unlink(missing_ok=True)


@api.get("/cargas/sil/imoveis/{eid}")
def sil_imoveis_status(eid: int, u: Usuario = Depends(admin_auditado), db: Session = Depends(get_db)):
    """Situação da carga (em andamento, concluído ou erro) e o total de linhas lidas. Só admin."""
    from app.services import carga_sil_imoveis as ic
    ex = db.get(Execucao, eid)
    if ex is None or ex.tipo != ic.TIPO or ex.sistema != ic.SISTEMA:
        raise HTTPException(404, "Execução não encontrada")
    return ic.resumo(ex)

"""Ficha do portal: as mesmas áreas da consulta interna, só do cidadão da sessão.

A leitura reaproveita os serviços da ficha (cemitério, fontes, máscara da SIL, endereço do imóvel).
O id não entra na URL: quem chama passa o cidadao_id da sessão. JWT de servidor não chega aqui.

Árvore: lê gold.genealogia_arestas (geração de gold.genealogia_estado). Não usa
app.genealogia.arvore.montar. Tabela ausente, geração ainda não gravada ou tempo esgotado
viram estado "indisponivel", sem exceção para a página.
"""
from datetime import date, datetime

from sqlalchemy import Boolean, Column, DateTime, Integer, MetaData, Numeric, String, Table, and_, func, or_, select, text
from sqlalchemy.orm import Session

from app.genealogia.rotulos import (
    LIMITE_FILHOS_HOMONIMO,
    classe_local,
    classe_mae_ou_pai,
    compor,
    genitores_fracos,
    lado_linha,
    rotulo,
    sexo_codigo,
)
from app.identity.cns import mascara as mascara_cns
from app.identity.nome import mascara_nome, mascara_texto
from app.identity.sexo import rotulo_sexo
from app.models.camadas import (
    Agendamento,
    Atendimento,
    DadoGold,
    DividaAtiva,
    EmpresaSil,
    Endereco,
    EscolaAluno,
    EscolaMatricula,
    Evento,
    Identificador,
    Imovel,
    ImovelPossuidor,
    Lancamento,
    UnidadeSaude,
    Vacinacao,
)
from app.services.vinculos import mascara_doc

# Fora do metadata do Alembic: a tabela nasce no PR da árvore. Aqui só se lê.
_META = MetaData()
ARESTAS = Table(
    "genealogia_arestas", _META,
    Column("origem", String),
    Column("destino", String),
    Column("sentido", String),
    Column("parentesco", String),
    Column("confianca", Numeric(4, 2)),
    Column("ativo", Boolean),
    Column("geracao", Integer),
    schema="gold",
)
ESTADO = Table(
    "genealogia_estado", _META,
    Column("id", Integer),
    Column("geracao", Integer),
    Column("populado_em", DateTime(timezone=True)),
    schema="gold",
)

_CAMPOS_CADASTRO = ("nome_mae", "nome_pai", "sexo")
_CHAVES_FONTE = ("vacinas", "consultas", "agendamentos", "imoveis", "lancamentos", "dividas", "empresas", "educacao", "cemiterio")


def _salvo(db: Session, fn, default):
    """Leitura opcional. Tabela ou função ausente desfaz só o savepoint e devolve o vazio."""
    try:
        with db.begin_nested():
            return fn()
    except Exception:
        return default


def _campo(d: DadoGold | None) -> dict:
    if d is None:
        return {"valor": None, "fonte": None, "atualizado_em": None}
    return {"valor": d.valor, "fonte": d.sistema, "atualizado_em": d.fonte_atualizado_em}


def cadastro(db: Session, cid: str) -> dict:
    """Recorte do cadastro: mãe, pai, sexo, CNS mascarado e endereço. Sem diagnóstico."""
    dados = {d.campo: d for d in db.scalars(select(DadoGold).where(
        DadoGold.cidadao_id == cid, DadoGold.mais_recente.is_(True), DadoGold.campo.in_(_CAMPOS_CADASTRO)))}
    cns = db.scalar(select(Identificador.valor).where(
        Identificador.cidadao_id == cid, Identificador.tipo == "cns").limit(1))
    ends = list(db.scalars(select(Endereco).where(Endereco.cidadao_id == cid)
                           .order_by(Endereco.mais_recente.desc(), Endereco.id.desc())))
    enderecos = [{"valor": e.logradouro, "fonte": e.sistema, "atualizado_em": e.fonte_atualizado_em,
                  "mais_recente": bool(e.mais_recente)} for e in ends]
    if not enderecos:
        extra = db.scalar(select(DadoGold).where(
            DadoGold.cidadao_id == cid, DadoGold.mais_recente.is_(True), DadoGold.campo == "endereco"))
        if extra and extra.valor:
            enderecos = [{"valor": extra.valor, "fonte": extra.sistema, "atualizado_em": extra.fonte_atualizado_em,
                          "mais_recente": True}]
    sexo = _campo(dados.get("sexo"))
    return {
        "nome_mae": _campo(dados.get("nome_mae")),
        "nome_pai": _campo(dados.get("nome_pai")),
        "sexo": sexo,
        "sexo_rotulo": rotulo_sexo(sexo["valor"]),
        "cns": mascara_cns(cns),
        "enderecos": enderecos,
    }


def _naturezas(db: Session, codigos: set[int]) -> dict[int, str]:
    if not codigos:
        return {}
    from sqlalchemy import bindparam
    q = text("SELECT codigo, descricao FROM ref.divida_natureza WHERE codigo IN :c").bindparams(
        bindparam("c", expanding=True))

    def ler():
        return {c: d for c, d in db.execute(q, {"c": sorted(codigos)}).all()}

    return _salvo(db, ler, {})


def _origem_divida(natureza_nome: str | None, imovel: str | None) -> str | None:
    if natureza_nome and imovel:
        return f"{natureza_nome} — imóvel {imovel}"
    if imovel:
        return f"Imóvel {imovel}"
    return natureza_nome or None


def _empresa(e: EmpresaSil) -> dict:
    """Mesma máscara da ficha interna. O portal nunca revela razão social, endereço ou bairro."""
    return {"ccm": e.ccm, "nome": mascara_nome(e.nome), "documento": mascara_doc(e.documento),
            "possui_debito": e.possui_debito, "endereco": mascara_texto(e.endereco, False),
            "bairro": mascara_texto(e.bairro, False)}


def tributario(db: Session, cid: str) -> dict:
    """Imóveis atuais e históricos, lançamentos, dívida ativa e empresas SIL do próprio cidadão."""
    from app.silver.endereco_imovel import endereco_do_imovel, enderecos_por_inscricoes

    empresas = list(db.scalars(select(EmpresaSil).where(EmpresaSil.cidadao_id == cid).order_by(EmpresaSil.ccm)))
    posses = list(db.scalars(select(ImovelPossuidor).where(ImovelPossuidor.cidadao_id == cid)
                             .order_by(ImovelPossuidor.ativo.desc(), ImovelPossuidor.desde.desc())))
    imoveis = {i.codi: i for i in db.scalars(select(Imovel).where(Imovel.codi.in_([p.codi for p in posses])))} if posses else {}
    chaves = [p.codi for p in posses] + [i.inscricao for i in imoveis.values() if i.inscricao]
    enderecos = _salvo(db, lambda: enderecos_por_inscricoes(db, chaves), {})
    from app.silver.faixa_lancamento import filtro_publico
    publico = filtro_publico()
    lancs = list(db.scalars(select(Lancamento).where(Lancamento.cidadao_id == cid, publico)
                            .order_by(Lancamento.vencimento.desc().nulls_last()).limit(200)))
    divs = list(db.scalars(select(DividaAtiva).where(DividaAtiva.cidadao_id == cid).order_by(DividaAtiva.ano.desc())))
    hoje = date.today()
    f = lambda v: None if v is None else float(v)  # noqa: E731
    naturezas = _naturezas(db, {d.natureza for d in divs if d.natureza is not None})
    insc_div = dict(db.execute(select(Imovel.codi, Imovel.inscricao).where(
        Imovel.codi.in_({d.codi for d in divs}))).all()) if divs else {}
    em_aberto = db.execute(select(Lancamento.valor, Lancamento.vencimento).where(
        Lancamento.cidadao_id == cid, Lancamento.pago.is_(False), publico)).all()
    total_lancs = db.scalar(select(func.count()).select_from(Lancamento).where(Lancamento.cidadao_id == cid, publico)) or 0
    vencido = [x for x in em_aberto if x.vencimento and x.vencimento < hoje]
    ativa = [d for d in divs if d.em_aberto]
    return {
        "totais": {"imoveis": len({p.codi for p in posses if p.ativo}),
                   "em_aberto": round(sum(f(x.valor) or 0 for x in em_aberto), 2), "parcelas_em_aberto": len(em_aberto),
                   "vencido": round(sum(f(x.valor) or 0 for x in vencido), 2), "parcelas_vencidas": len(vencido),
                   "divida_ativa": round(sum(f(d.saldo) or 0 for d in ativa), 2), "inscricoes_divida": len(ativa),
                   "protestada": any((d.protestos or 0) > 0 for d in ativa), "empresas": len(empresas),
                   "lancamentos": total_lancs},
        "imoveis": [{"codi": p.codi, "inscricao": getattr(imoveis.get(p.codi), "inscricao", None),
                     "numero": getattr(imoveis.get(p.codi), "numero", None),
                     "complemento": getattr(imoveis.get(p.codi), "complemento", None),
                     "endereco": endereco_do_imovel(enderecos, p.codi, getattr(imoveis.get(p.codi), "inscricao", None)),
                     "desde": p.desde, "ate": p.ate, "ativo": bool(p.ativo)} for p in posses],
        "lancamentos": [{"exercicio": x.exercicio, "tributo": x.tributo, "parcela": x.parcela,
                         "vencimento": x.vencimento, "valor": f(x.valor), "pago": bool(x.pago),
                         "situacao": "pago" if x.pago else ("vencido" if x.vencimento and x.vencimento < hoje else "a_vencer")}
                        for x in lancs],
        "dividas": [{"ano": d.ano, "inscrita_em": d.inscricao, "saldo": f(d.saldo), "em_aberto": bool(d.em_aberto),
                     "extinta": bool(d.extinta), "protestos": d.protestos or 0,
                     "origem": _origem_divida(naturezas.get(d.natureza), insc_div.get(d.codi) or d.codi)}
                    for d in divs],
        "empresas": [_empresa(e) for e in empresas],
    }


def saude(db: Session, cid: str) -> dict:
    """Vacinas, consultas e agendamentos. Sem diagnóstico e sem anotação clínica."""
    from app.silver.fatos import nomes, rotulo_especialidade

    uni = _salvo(db, lambda: {x.codigo: x.nome for x in db.scalars(select(UnidadeSaude))}, {})
    esp = _salvo(db, lambda: nomes(db)["especialidades"], {})
    hoje = date.today()
    ag = list(db.scalars(select(Agendamento).where(Agendamento.cidadao_id == cid, Agendamento.data_consulta >= hoje)
                         .order_by(Agendamento.data_consulta).limit(50)))
    at = list(db.scalars(select(Atendimento).where(Atendimento.cidadao_id == cid)
                         .order_by(Atendimento.data.desc().nulls_last()).limit(200)))
    va = list(db.scalars(select(Vacinacao).where(Vacinacao.cidadao_id == cid)
                         .order_by(Vacinacao.data.desc().nulls_last()).limit(200)))
    conta = lambda m: db.scalar(select(func.count()).select_from(m).where(m.cidadao_id == cid)) or 0  # noqa: E731
    return {
        "totais": {"atendimentos": conta(Atendimento), "vacinas": conta(Vacinacao)},
        "proximos": [{"data": a.data_consulta, "unidade": uni.get(a.unidade),
                      "especialidade": rotulo_especialidade(a.especialidade, esp), "dias_espera": a.dias_espera} for a in ag],
        "atendimentos": [{"data": a.data, "unidade": uni.get(a.unidade),
                          "especialidade": rotulo_especialidade(a.especialidade, esp)} for a in at],
        "vacinas": [{"data": v.data, "vacina": v.vacina, "dose": v.dose, "unidade": uni.get(v.unidade)} for v in va],
    }


def _matricula(m: EscolaMatricula) -> dict:
    return {"escola": m.escola, "unidade": m.unidade, "turma": m.turma, "inativa": not m.atual,
            "data_alteracao": m.data_alteracao.date().isoformat() if isinstance(m.data_alteracao, datetime)
            else (m.data_alteracao.isoformat() if m.data_alteracao else None)}


def educacao(db: Session, cid: str) -> dict:
    """Só as matrículas do autenticado. Sem CPF, endereço ou responsável de outra pessoa."""
    alunos = list(db.scalars(select(EscolaAluno).where(
        EscolaAluno.cidadao_id == cid, EscolaAluno.status_vinculo == "vinculado", EscolaAluno.excluido.is_(False))
        .order_by(EscolaAluno.alu_id)))
    saida = []
    for a in alunos:
        mats = list(db.scalars(select(EscolaMatricula).where(
            EscolaMatricula.alu_id == a.alu_id, EscolaMatricula.excluida.is_(False))
            .order_by(EscolaMatricula.mtu_id.desc())))
        saida.append({"inativo": a.situacao != 1,
                      "matricula_atual": next((_matricula(x) for x in mats if x.atual), None),
                      "historico": [_matricula(x) for x in mats]})
    return {"matriculas": saida}


def cemiterio(db: Session, cid: str) -> dict:
    """Vínculos da própria pessoa. Não lista os outros titulares da sepultura."""
    from app.services import ficha_cidadao
    vazio = {"titular": [], "autorizado": [], "leilao": [], "sepultamento": []}
    return _salvo(db, lambda: ficha_cidadao.cemiterio(db, cid), vazio)


def fontes(db: Session) -> dict:
    from app.services import ficha_cidadao
    vazio = {"carregadas": {k: False for k in _CHAVES_FONTE},
             "nao_integradas": [a for a, _b in ficha_cidadao.NAO_INTEGRADAS]}
    return _salvo(db, lambda: ficha_cidadao.fontes(db), vazio)


def linha(db: Session, cid: str, limite: int = 50, antes: str | None = None) -> dict:
    """Eventos do próprio cidadão. SEI não entra no portal."""
    q = select(Evento).where(Evento.cidadao_id == cid)
    if antes:
        q = q.where(Evento.data < date.fromisoformat(antes))
    teto = max(1, min(limite, 200))
    eventos = []
    for e in db.scalars(q.order_by(Evento.data.desc(), Evento.id.desc()).limit(teto)):
        if (e.area or "").lower() == "sei" or (e.fonte or "").upper() == "SEI":
            continue
        eventos.append({"data": e.data, "area": e.area, "tipo": e.tipo, "titulo": e.titulo, "fonte": e.fonte})
    return {"eventos": eventos}


def _vinculo(eu: str, origem: str, sentido: str, parentesco: str, *, destino: str | None = None,
            papel_anterior: str = "ego", sexo: str | None = None, lado: str | None = None,
            via: str | None = None) -> str:
    """Rótulo da outra ponta em relação à pessoa central, pelo papel acumulado no caminho.

    `eu` é a pessoa já conhecida (a central no primeiro salto, o intermediário no segundo).
    O sexo é o da pessoa rotulada, já normalizado ou ainda no código do cadastro.
    """
    outra = destino if destino is not None else ("" if origem == eu else eu)
    classe = classe_local(eu, origem, outra, sentido, parentesco)
    tipo = compor(papel_anterior, classe)
    sx = sexo if sexo in ("M", "F") else sexo_codigo(sexo)
    return rotulo(tipo, sx, lado=lado, via=via)


def _mapa_sexo(db: Session, ids: set[str]) -> dict[str, str | None]:
    if not ids:
        return {}
    from app.models.camadas import DadoGold
    linhas = db.execute(select(DadoGold.cidadao_id, DadoGold.valor).where(
        DadoGold.cidadao_id.in_(ids), DadoGold.campo == "sexo", DadoGold.mais_recente.is_(True))).all()
    saida: dict[str, str | None] = {}
    for cid, valor in linhas:
        codigo = sexo_codigo(valor)
        if cid not in saida or codigo is not None:
            saida[cid] = codigo
    return saida


def _nomes_cidadaos(db: Session, ids: set[str]) -> dict[str, str]:
    from app.models.camadas import Cidadao
    if not ids:
        return {}
    linhas = db.execute(select(Cidadao.cidadao_id, Cidadao.nome).where(Cidadao.cidadao_id.in_(ids))).all()
    saida = {i: "Nome não informado" for i in ids}
    for cid, nome in linhas:
        saida[cid] = (nome or "").strip() or "Nome não informado"
    return saida


def _nome(db: Session, cid: str) -> str:
    from app.models.camadas import Cidadao
    c = db.get(Cidadao, cid)
    return (c.nome or "").strip() or "Nome não informado" if c else "Nome não informado"


def _cortar_filhos_do_nivel(candidatos: list[tuple]) -> list[tuple]:
    """Limita os filhos exibidos de cada nó. A aresta continua gravada."""
    por_conhecido: dict[str, list[tuple]] = {}
    for item in candidatos:
        por_conhecido.setdefault(item[1], []).append(item)
    manter: set[int] = set()
    for itens in por_conhecido.values():
        filhos = [i for i in itens if i[2] == "filho"]
        outros = [i for i in itens if i[2] != "filho"]
        if len(filhos) >= LIMITE_FILHOS_HOMONIMO:
            filhos = sorted(filhos, key=lambda i: (-float(i[8] or 0), i[0]))[:LIMITE_FILHOS_HOMONIMO]
        for i in outros + filhos:
            manter.add(id(i))
    return [i for i in candidatos if id(i) in manter]


def _genealogia(db: Session, cid: str) -> dict:
    if db.bind.dialect.name == "postgresql":
        _salvo(db, lambda: db.execute(text("SET LOCAL statement_timeout = '10s'")), None)
    row = db.execute(select(ESTADO.c.geracao, ESTADO.c.populado_em).where(ESTADO.c.id == 1)).first()
    if row is None or row.populado_em is None:
        return {"estado": "indisponivel", "parentes": []}
    geracao = int(row.geracao)
    vistos = {cid}
    fronteira = [cid]
    papeis = {cid: "ego"}
    # parentesco da aresta que ligou cada pessoa a quem veio antes (serve para paterno/materno)
    chegada: dict[str, str] = {}
    # outro, conhecido, classe, tipo, origem, destino, sentido, parentesco, confianca
    achados: list[tuple] = []
    for _nivel in range(2):
        if not fronteira or len(achados) >= 80:
            break
        cond = and_(
            ARESTAS.c.geracao == geracao,
            or_(ARESTAS.c.ativo.is_(True), ARESTAS.c.ativo.is_(None)),
            or_(ARESTAS.c.origem.in_(fronteira), ARESTAS.c.destino.in_(fronteira)),
        )
        linhas = db.execute(select(
            ARESTAS.c.origem, ARESTAS.c.destino, ARESTAS.c.sentido, ARESTAS.c.parentesco,
            ARESTAS.c.confianca).where(cond)).all()
        marca = set(fronteira)
        brutos: list[tuple] = []
        ja_neste_nivel: set[str] = set()
        for origem, destino, sentido, parentesco, confianca in linhas:
            if origem in marca and destino not in vistos:
                outro, conhecido = destino, origem
            elif destino in marca and origem not in vistos:
                outro, conhecido = origem, destino
            else:
                continue
            if outro in ja_neste_nivel:
                continue
            ja_neste_nivel.add(outro)
            classe = classe_local(conhecido, origem, destino, sentido or "", parentesco or "")
            tipo = compor(papeis.get(conhecido, "outro"), classe)
            nota = float(confianca or 0)
            brutos.append((outro, conhecido, classe, tipo, origem, destino, sentido or "", parentesco or "", nota))
        proxima: list[str] = []
        for outro, conhecido, _classe, tipo, origem, destino, sentido, parentesco, nota in _cortar_filhos_do_nivel(brutos):
            if outro in vistos or len(achados) >= 80:
                continue
            vistos.add(outro)
            papeis[outro] = tipo
            chegada[outro] = parentesco
            proxima.append(outro)
            achados.append((outro, conhecido, tipo, origem, destino, sentido, parentesco, nota))
        fronteira = proxima
    if not achados:
        return {"estado": "vazio", "parentes": []}
    ids = {item[0] for item in achados} | {item[1] for item in achados}
    sexos = _salvo(db, lambda: _mapa_sexo(db, ids), {})
    nomes = _salvo(db, lambda: _nomes_cidadaos(db, ids | {cid}), {})
    candidatos_genitor = []
    for outro, conhecido, tipo, _origem, _destino, _sentido, parentesco, nota in achados:
        if conhecido != cid or tipo != "genitor":
            continue
        classe_genitor = classe_mae_ou_pai(parentesco)
        if classe_genitor:
            candidatos_genitor.append((outro, classe_genitor, float(nota or 0)))
    fracos = genitores_fracos(candidatos_genitor)
    parentes: list[dict] = []
    for outro, conhecido, tipo, origem, destino, sentido, parentesco, _nota in achados:
        lado = lado_linha(sexos.get(conhecido), chegada.get(conhecido)) if tipo == "avo" else None
        via = nomes.get(conhecido) if conhecido != cid else None
        parentes.append({
            "nome": nomes.get(outro) or _nome(db, outro),
            "parentesco": fracos.get(outro) or _vinculo(
                conhecido, origem, sentido, parentesco, destino=destino,
                papel_anterior=papeis.get(conhecido, "ego"), sexo=sexos.get(outro),
                lado=lado, via=via),
        })
    return {"estado": "ok", "parentes": parentes}


def genealogia(db: Session, cid: str) -> dict:
    """Vizinhança em gold.genealogia_arestas. Só nome e parentesco saem daqui."""
    try:
        with db.begin_nested():
            bruto = _genealogia(db, cid)
    except Exception:
        return {"estado": "indisponivel", "parentes": []}
    parentes = []
    for p in bruto.get("parentes") or []:
        nome = str(p.get("nome") or "").strip() or "Nome não informado"
        vinculo = str(p.get("parentesco") or "").strip() or "parente"
        parentes.append({"nome": nome, "parentesco": vinculo})
    estado = bruto.get("estado") if bruto.get("estado") in ("ok", "vazio", "indisponivel") else "indisponivel"
    if estado == "ok" and not parentes:
        estado = "vazio"
    return {"estado": estado, "parentes": parentes if estado == "ok" else []}

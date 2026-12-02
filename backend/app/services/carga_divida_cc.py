"""Janela diária e backfill da dbo.Divida_Conta_Corrente.

A incremental desta tabela não usa a marca d'água como início da leitura. Ela lê só
Data_Movimentacao dos últimos N dias (DIVIDA_CC_JANELA_DIAS, padrão 7). Se a marca estiver
mais antiga que a janela, ou se a bronze estiver vazia, a lacuna é encaminhada à carga
histórica — a incremental não relê o arquivo desde 1995.

A histórica anda em fatias de um mês de Data_Movimentacao, com teto de horas e de linhas.
O checkpoint (data + chave do keyset v2) fica em controle.checkpoints_carga.backfill e em
ultima_chave. Nada é zerado: o ponto de partida é o mais adiantado entre esse cursor e o
maior keyset já gravado na bronze *antes* da janela.

Queda OperationalError 20047: o mesmo lote é tentado de novo, com reconexão, no máximo 3
vezes. Esgotadas, a execução fica `pausada` (retomável), não `falha`.

Prata e ouro globais (~3 h) não rodam no meio de uma fatia. Rodam uma vez quando o cursor
histórico alcança a janela da incremental. A incremental diária continua podendo reconstruir
se a bronze recente mudou.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_engine
from app.models.camadas import RegistroBronze
from app.models.controle import CheckpointCarga, Parametro

log = logging.getLogger("sigpmf.carga_divida")

SISTEMA = "DIVIDA"
TABELA = "Divida_Conta_Corrente"
CONECTOR = "divida"
CAMPO = "Data_Movimentacao"
TENTATIVAS = 3
CHAVE_CEDER = "divida_cc_ceder"
_ORDEM_INT = frozenset({"Sequencia", "ANO"})
_CLASSES_QUEDA = frozenset({"OperationalError", "InterfaceError", "MSSQLDriverException"})

MSG_PAUSA = (
    "Carga pausada: queda de conexão com a origem (erro 20047) após 3 tentativas no mesmo lote. "
    "O que já entrou foi mantido. A histórica retoma do checkpoint; a incremental diária relê só a janela."
)


class QuedaConexao(Exception):
    """20047 esgotou as 3 tentativas do mesmo lote. A execução deve ficar pausada."""

    def __init__(self, original: BaseException):
        self.original = original
        super().__init__(MSG_PAUSA)


def protegida(sistema: str, tabela: str) -> bool:
    return sistema == SISTEMA and str(tabela).split(".")[-1] == TABELA


def janela_dias() -> int:
    return int(get_settings().divida_cc_janela_dias)


def teto_horas() -> int:
    return int(get_settings().divida_cc_historica_teto_h)


def max_linhas() -> int:
    return int(get_settings().divida_cc_historica_max_linhas)


def historica_habilitada() -> bool:
    return bool(get_settings().divida_cc_historica_habilitada)


def inicio_janela(agora: datetime | None = None) -> datetime:
    """Meia-noite local (fuso da agenda) de hoje menos N dias. Ingênuo, como a origem guarda a data."""
    agora = agora or datetime.now(UTC)
    if agora.tzinfo is None:
        agora = agora.replace(tzinfo=UTC)
    dia = agora.astimezone(ZoneInfo(get_settings().agenda_fuso)).date()
    return datetime(dia.year, dia.month, dia.day) - timedelta(days=janela_dias())


def fim_mes(dt: datetime) -> datetime:
    """Primeiro instante do mês seguinte (exclusivo)."""
    if dt.month == 12:
        return datetime(dt.year + 1, 1, 1)
    return datetime(dt.year, dt.month + 1, 1)


def mes_seguinte(exclusivo: datetime) -> datetime:
    return fim_mes(exclusivo)


def parse_data(valor) -> datetime | None:
    if valor is None or valor == "":
        return None
    if isinstance(valor, datetime):
        return valor.replace(tzinfo=None) if valor.tzinfo else valor
    try:
        dt = datetime.fromisoformat(str(valor).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.replace(tzinfo=None)
    return dt


def eh_20047(exc: BaseException) -> bool:
    """True só para queda de conexão com número 20047. Timeout e outros erros não entram."""
    atual: BaseException | None = exc
    visto: set[int] = set()
    while atual is not None and id(atual) not in visto:
        visto.add(id(atual))
        nome = type(atual).__name__
        args = getattr(atual, "args", ())
        numero = args[0] if args and isinstance(args[0], int) and not isinstance(args[0], bool) else None
        texto = " ".join(a.decode("utf-8", "replace") if isinstance(a, (bytes, bytearray)) else str(a) for a in args)
        if nome in _CLASSES_QUEDA and (numero == 20047 or "20047" in texto):
            return True
        atual = getattr(atual, "orig", None) or atual.__cause__
    return False


def _abre(bruto):
    from app.services.carga_completa import CheckpointIncompativel, abre_cursor
    if bruto is None:
        return None
    try:
        return abre_cursor(SISTEMA, TABELA, bruto)
    except CheckpointIncompativel:
        return None


def _antes(cursor: tuple | None, inicio: datetime) -> tuple | None:
    if not cursor:
        return None
    data = parse_data(cursor[0])
    if data is None or data >= inicio:
        return None
    return cursor


def _max_cursor(a: tuple | None, b: tuple | None) -> tuple | None:
    if a is None:
        return b
    if b is None:
        return a
    return a if a >= b else b


def _cp(db: Session, criar: bool) -> CheckpointCarga | None:
    from app.bronze.ingestao import ambiente_da_origem
    amb = ambiente_da_origem(SISTEMA)
    cp = db.scalar(select(CheckpointCarga).where(
        CheckpointCarga.sistema == SISTEMA, CheckpointCarga.tabela == TABELA, CheckpointCarga.ambiente == amb))
    if cp is None and criar:
        cp = CheckpointCarga(sistema=SISTEMA, tabela=TABELA, ambiente=amb, posicao=0, concluida=False)
        db.add(cp)
        db.flush()
    return cp


def _chave_dados(dados: dict) -> tuple | None:
    from app.services.carga_completa import ordem
    vals = []
    for col in ordem(SISTEMA, TABELA):
        bruto = dados.get(col) if isinstance(dados, dict) else None
        if col == CAMPO:
            v = parse_data(bruto)
        elif col in _ORDEM_INT:
            try:
                v = int(bruto)
            except (TypeError, ValueError):
                return None
        else:
            if bruto is None:
                return None
            v = str(bruto)
        if v is None:
            return None
        vals.append(v)
    return tuple(vals)


def _da_bronze(db: Session, inicio: datetime) -> tuple[tuple | None, datetime | None]:
    """Maior keyset já gravado antes da janela. Sem COUNT. Não olha a bronze da janela recente."""
    limite = inicio.replace(tzinfo=UTC)
    maior = db.scalar(select(func.max(RegistroBronze.atualizado_origem_em)).where(
        RegistroBronze.sistema_origem == SISTEMA, RegistroBronze.tabela == TABELA,
        RegistroBronze.quarentena.is_(None), RegistroBronze.atualizado_origem_em < limite))
    if maior is None:
        return None, None
    linhas = list(db.scalars(select(RegistroBronze.dados).where(
        RegistroBronze.sistema_origem == SISTEMA, RegistroBronze.tabela == TABELA,
        RegistroBronze.quarentena.is_(None), RegistroBronze.atualizado_origem_em == maior).limit(20001)))
    if len(linhas) > 20000:
        return None, parse_data(maior)
    melhor = None
    for dados in linhas:
        chave = _chave_dados(dados or {})
        if chave is not None and (melhor is None or chave > melhor):
            melhor = chave
    if melhor is not None and parse_data(melhor[0]) is not None and parse_data(melhor[0]) < inicio:
        return melhor, None
    return None, parse_data(maior)


def ponto_de_partida(db: Session, agora: datetime | None = None) -> tuple[tuple | None, datetime | None, datetime | None]:
    """(cursor, desde solto, fim exclusivo da fatia). Cursores dentro da janela não apagam o buraco anterior."""
    inicio = inicio_janela(agora)
    cp = _cp(db, criar=False)
    cursor_salvo = None
    fatia = None
    if cp is not None:
        bf = cp.backfill if isinstance(cp.backfill, dict) else {}
        cursor_salvo = _max_cursor(_antes(_abre(bf.get("cursor")), inicio), _antes(_abre(cp.ultima_chave), inicio))
        fatia = parse_data(bf.get("fatia_fim"))
    cursor_bronze, desde = _da_bronze(db, inicio)
    cursor = _max_cursor(cursor_salvo, _antes(cursor_bronze, inicio))
    if cursor is None:
        return None, desde if desde is not None and desde < inicio else None, None
    if fatia is None or fatia <= parse_data(cursor[0]):
        fatia = fim_mes(parse_data(cursor[0]) or cursor[0])
    return cursor, None, fatia


def pendente(db: Session, agora: datetime | None = None) -> bool:
    """Há buraco entre o que já está na bronze/checkpoint e o início da janela diária."""
    if not historica_habilitada():
        return False
    cp = _cp(db, criar=False)
    if cp is not None and isinstance(cp.backfill, dict) and cp.backfill.get("concluido") is True:
        return False
    inicio = inicio_janela(agora)
    cursor, desde, _fatia = ponto_de_partida(db, agora)
    if cursor is None and desde is None:
        return True
    if desde is not None and desde < inicio:
        return True
    return cursor is not None and parse_data(cursor[0]) < inicio


def desde_conta_corrente(db: Session, ex_id: int, sistema: str, tabela: str, campo: str | None,
                         cols: tuple | list) -> tuple[tuple[str, datetime], str | None] | None:
    """None = esta tabela segue a marca d'água normal. Senão, (desde, aviso ou None)."""
    if not protegida(sistema, tabela) or not campo or campo not in cols:
        return None
    from app.services.carga_completa import marca_dagua
    inicio = inicio_janela()
    marca = marca_dagua(db, sistema, tabela)
    aviso = None
    if pendente(db):
        if marca is None or marca < inicio:
            quando = f"{marca:%Y-%m-%d %H:%M}" if marca is not None else "sem histórico na bronze"
            aviso = (f"{sistema}.{tabela}: marca d'água {quando} é anterior à janela de {janela_dias()} dias "
                     f"(desde {inicio:%Y-%m-%d}). A incremental não relê o histórico; "
                     "a lacuna foi encaminhada à carga histórica.")
        else:
            aviso = (f"{sistema}.{tabela}: a bronze recente está na janela de {janela_dias()} dias "
                     f"(desde {inicio:%Y-%m-%d}), mas o histórico anterior ainda não alcançou essa data. "
                     "A incremental não relê o passado; a lacuna foi encaminhada à carga histórica.")
        _encaminhar(db, ex_id, marca, inicio)
    return (campo, inicio), aviso


def _encaminhar(db: Session, ex_id: int, marca: datetime | None, inicio: datetime) -> None:
    cp = _cp(db, criar=True)
    bf = dict(cp.backfill or {})
    bf["encaminhada_em"] = datetime.now(UTC).isoformat()
    bf["marca"] = marca.isoformat() if marca is not None else None
    bf["janela_desde"] = inicio.isoformat()
    bf["concluido"] = False
    cp.backfill = bf
    cp.execucao_id = ex_id


def _grava_cursor(cp: CheckpointCarga, cursor: tuple | None, fatia_fim: datetime | None, ex_id: int,
                  concluido: bool) -> None:
    from app.services.carga_completa import fecha_cursor
    bf = dict(cp.backfill or {})
    if cursor is not None:
        envelope = fecha_cursor(SISTEMA, TABELA, cursor)
        bf["cursor"] = envelope
        cp.ultima_chave = envelope
    if fatia_fim is not None:
        bf["fatia_fim"] = fatia_fim.isoformat()
    bf["concluido"] = concluido
    cp.backfill = bf
    cp.execucao_id = ex_id
    cp.atualizado_em = datetime.now(UTC)


def ler_com_retry(leitor, conn, sistema: str, tabela: str, pol, cursor, limite: int, desde=None, ate=None,
                  ex_id: int | None = None):
    """Relê o mesmo lote após 20047, no máximo 3 vezes, reabrindo a conexão entre as tentativas."""
    from app.services.carga_completa import _log_duravel, le_proxima_pagina
    erro: BaseException | None = None
    for tentativa in range(1, TENTATIVAS + 1):
        try:
            if conn is None:
                conn = leitor.abrir()
            return conn, le_proxima_pagina(leitor, conn, sistema, tabela, pol, cursor, limite, desde=desde, ate=ate)
        except Exception as exc:
            if not eh_20047(exc):
                raise
            erro = exc
            if ex_id is not None:
                _log_duravel(ex_id, "WARN",
                             f"{sistema}.{tabela}: queda de conexão com a origem (erro 20047), "
                             f"tentativa {tentativa} de {TENTATIVAS} no mesmo lote.")
            if conn is not None:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001 - a conexão já caiu
                    pass
                conn = None
            if tentativa == TENTATIVAS:
                break
    raise QuedaConexao(erro or RuntimeError("20047"))


def pedido_cessao(ex_id: int) -> bool:
    with get_engine().connect() as c:
        valor = c.execute(select(Parametro.valor).where(Parametro.chave == CHAVE_CEDER)).scalar()
    return valor == str(ex_id)


def _gravar_cessao(db: Session, ex_id: int) -> None:
    stmt = pg_insert(Parametro).values(
        chave=CHAVE_CEDER, valor=str(ex_id), descricao="A histórica da dívida cede a vez à incremental diária.")
    stmt = stmt.on_conflict_do_update(index_elements=["chave"], set_={"valor": str(ex_id)})
    db.execute(stmt)
    db.commit()


def _apagar_cessao(db: Session) -> None:
    db.execute(delete(Parametro).where(Parametro.chave == CHAVE_CEDER))
    db.commit()


def ceder_historica(db: Session, timeout_s: float = 180) -> bool:
    """Se a histórica da dívida está em andamento, pede que ela pare no próximo lote e espera."""
    import time

    from app.services import carga_completa as ccomp
    ex = ccomp.ativa(db, SISTEMA)
    if ex is None or ex.modo != "historica":
        return False
    _gravar_cessao(db, ex.id)
    limite = time.monotonic() + timeout_s
    while time.monotonic() < limite:
        db.expire_all()
        atual = db.get(type(ex), ex.id)
        if atual is None or atual.status != "em_andamento":
            _apagar_cessao(db)
            return True
        time.sleep(0.2)
    return False


def _data_linha(row, ordem: tuple[str, ...]) -> datetime | None:
    bruto = row.get(ordem[0]) if isinstance(row, dict) else row[0]
    return parse_data(bruto)


def executa(db: Session, ex, conector: str, sistema: str, leitor, agora: datetime | None = None) -> None:
    """Uma fatia do backfill. Não zera checkpoint nem bronze. Não lê a janela da incremental.

    `agora` fixa o relógio da janela. None (produção) usa datetime.now(UTC).
    """
    import time

    from app.bronze.ingestao import ingere
    from app.connectors.sqlserver.politicas import politica
    from app.core import recursos
    from app.models.controle import Log
    from app.services import carga_completa as ccomp
    from app.services.diagnostico import linha_json

    if conector != CONECTOR:
        raise ccomp.Bloqueado("A carga histórica por fatia existe só para a dívida.")
    s = get_settings()
    pol = politica(sistema)
    cols = pol.colunas_select(TABELA)
    ordem = ccomp.ordem(sistema, TABELA)
    agora = agora or datetime.now(UTC)
    inicio = inicio_janela(agora)
    cp = _cp(db, criar=True)
    if isinstance(cp.backfill, dict) and cp.backfill.get("concluido") is True:
        return ccomp._finaliza(db, ex, "sucesso",
                               "Carga histórica da conta corrente já alcançou a janela da incremental. "
                               "Nada foi relido e a prata/ouro não foram refeitas.")
    cursor, desde_solto, fatia = ponto_de_partida(db, agora)
    if cursor is not None and parse_data(cursor[0]) is not None and parse_data(cursor[0]) >= inicio:
        return ccomp._finaliza(db, ex, "sucesso",
                               "Carga histórica da conta corrente já alcançou a janela da incremental. "
                               "Nada foi relido e a prata/ouro não foram refeitas.")
    if desde_solto is None and cursor is None and not pendente(db, agora):
        return ccomp._finaliza(db, ex, "sucesso",
                               "Carga histórica da conta corrente sem lacuna antes da janela.")
    db.add(Log(execucao_id=ex.id, nivel="INFO", mensagem=(
        f"{SISTEMA}.{TABELA}: backfill "
        + (f"desde o checkpoint {parse_data(cursor[0]):%Y-%m-%d}" if cursor else
           f"desde {desde_solto:%Y-%m-%d} (sem chave completa; o dia é relido sem duplicar)" if desde_solto else
           "desde o início da PK (bronze histórica vazia)")
        + f", janela da incremental a partir de {inicio:%Y-%m-%d}, "
        f"teto {teto_horas()} h / {max_linhas()} linhas. Sem COUNT na origem.")))
    ex.etapa, ex.tabela_atual, ex.total_origem = "leitura", TABELA, None
    ex.atualizado_em = datetime.now(UTC)
    db.commit()
    t0 = time.monotonic()
    limite_s = teto_horas() * 3600
    lidos_exec = 0
    conn = None
    pulso = ccomp._pulso_leitura(ex.id)
    motivo_fim = "andamento"
    try:
        conn = leitor.abrir()
        while True:
            db.refresh(ex)
            if ex.cancelar:
                motivo_fim = "cancelada"
                break
            if pedido_cessao(ex.id):
                motivo_fim = "cessao"
                break
            disco = recursos.motivo_disco_cheio(recursos.limite_pausa(), exige_leitura=True)
            if disco:
                ex.pausa_motivo = disco
                motivo_fim = "disco"
                break
            if time.monotonic() - t0 >= limite_s:
                motivo_fim = "teto_tempo"
                break
            if lidos_exec >= max_linhas():
                motivo_fim = "teto_linhas"
                break
            ate_dt = min(fatia, inicio) if fatia is not None else None
            ate = (CAMPO, ate_dt) if ate_dt is not None else None
            desde = (CAMPO, desde_solto) if desde_solto is not None and cursor is None else None
            ccomp.sinal_de_vida(ex.id, "leitura", cp.posicao, None)
            ccomp._subetapa_leitura(ex.id, TABELA, cp.posicao, None)
            try:
                conn, (brutas, novo, persistido) = ler_com_retry(
                    leitor, conn, sistema, TABELA, pol, cursor, s.carga_lote, desde=desde, ate=ate, ex_id=ex.id)
            except QuedaConexao:
                motivo_fim = "queda"
                break
            desde_solto = None
            if fatia is None and brutas:
                primeira = _data_linha(brutas[0], ordem)
                if primeira is None:
                    raise ccomp.ChaveInvalida(f"{TABELA}: Data_Movimentacao ilegível na primeira linha da fatia.")
                fatia = fim_mes(primeira)
                limite_fatia = min(fatia, inicio)
                if any((_data_linha(r, ordem) or limite_fatia) >= limite_fatia for r in brutas):
                    dentro = [r for r in brutas if (_data_linha(r, ordem) or limite_fatia) < limite_fatia]
                    brutas = dentro
                    if brutas:
                        vals = ccomp._valores_chave(brutas[-1], ordem, cols)
                        novo, persistido = vals, ccomp.fecha_cursor(sistema, TABELA, vals)
                    else:
                        novo, persistido = cursor, None
            if brutas:
                linhas = [linha_json(r, cols) for r in brutas]
                c = ingere(db, sistema, TABELA, cc_chave(), CAMPO, linhas, ex.id, s.carga_lote, confirmar=False)
                for k in ("lidos", "novos", "atualizados", "ignorados", "lotes"):
                    setattr(ex, k, (getattr(ex, k) or 0) + c[k])
                cp.posicao = (cp.posicao or 0) + len(linhas)
                lidos_exec += len(linhas)
                if persistido is not None:
                    cursor = novo
                _grava_cursor(cp, cursor, fatia, ex.id, False)
                ex.processadas_etapa = cp.posicao
                ex.atualizado_em = datetime.now(UTC)
                db.commit()
            pagina_curta = len(brutas) < s.carga_lote
            if not pagina_curta:
                if s.carga_pausa_ms:
                    time.sleep(s.carga_pausa_ms / 1000)
                continue
            if fatia is None or min(fatia, inicio) >= inicio:
                motivo_fim = "janela"
                break
            if not brutas:
                fatia = mes_seguinte(fatia)
                _grava_cursor(cp, cursor, fatia, ex.id, False)
                db.commit()
                continue
            fatia = mes_seguinte(fatia)
            _grava_cursor(cp, cursor, fatia, ex.id, False)
            db.commit()
            motivo_fim = "mes"
            break
    finally:
        pulso.__exit__(None, None, None)
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
    ex.tabela_atual = None
    if motivo_fim == "cancelada":
        return ccomp._finaliza(db, ex, "cancelada",
                               "Carga histórica da conta corrente cancelada. O checkpoint foi mantido.")
    if motivo_fim == "disco":
        return ccomp._finaliza(db, ex, "pausada", f"Carga histórica pausada: {ex.pausa_motivo}")
    if motivo_fim == "queda":
        ex.pausa_motivo = "queda_origem_20047"
        return ccomp._finaliza(db, ex, "pausada", MSG_PAUSA)
    if motivo_fim == "cessao":
        _apagar_cessao(db)
        return ccomp._finaliza(
            db, ex, ccomp.STATUS_PARCIAL,
            "Carga histórica da conta corrente cedeu a vez à incremental diária. "
            f"Checkpoint mantido ({lidos_exec} linhas nesta execução). A próxima fatia continua daqui.")
    if motivo_fim == "janela":
        # Uma vez, quando o cursor chega na janela. Fatia parcial não passa por aqui.
        # Se a bronze não mudou, _camadas pula a reconstrução. concluido só depois do sucesso,
        # para uma queda no meio da prata não marcar o buraco como fechado.
        ccomp._camadas(db, ex, conector, sistema)
        _grava_cursor(cp, cursor, inicio, ex.id, True)
        db.commit()
        return None
    texto_teto = {
        "teto_tempo": f"teto de {teto_horas()} h",
        "teto_linhas": f"teto de {max_linhas()} linhas",
        "mes": "fim da fatia mensal",
        "andamento": "fim da fatia",
    }[motivo_fim]
    return ccomp._finaliza(
        db, ex, ccomp.STATUS_PARCIAL,
        f"Carga histórica da conta corrente parcial ({texto_teto}): {lidos_exec} linhas nesta execução. "
        "Prata e ouro não foram reconstruídos; a próxima execução continua do checkpoint, sem reler o já gravado.")


def cc_chave():
    from app.ingestion.mapeamentos import MAPEAMENTOS
    return MAPEAMENTOS[(SISTEMA, TABELA)]["chave"]


def esperar(db: Session, ex_id: int, segundos: float, parar=None):
    """Espera a execução sair de em_andamento, no máximo `segundos`. Não marca a agenda como demorada."""
    import time

    from app.models.controle import Execucao
    limite = time.monotonic() + segundos
    while True:
        db.expire_all()
        ex = db.get(Execucao, ex_id)
        if ex is None or ex.status != "em_andamento" or time.monotonic() > limite or (parar is not None and parar.is_set()):
            return ex
        time.sleep(min(get_settings().agenda_intervalo_s, 30))

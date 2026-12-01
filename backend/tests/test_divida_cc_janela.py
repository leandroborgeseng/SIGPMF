"""Janela diária e backfill da conta corrente. Só dados fictícios (prefixo ZZJAN); sem CPF.

Critérios:
- fatia retomada não duplica a bronze;
- incremental com bronze antiga lê só a janela e encaminha a lacuna;
- OperationalError 20047: 3 tentativas no mesmo lote e, então, status pausada;
- a agenda da dívida fica no sucesso da incremental e não fica demorada por causa da histórica;
- nenhuma página da conta corrente emite COUNT(*).
"""
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, func, select

from app.bronze.ingestao import hash_registro
from app.connectors.sqlserver.connector import ConfigSqlServer, SqlServerConnector, depois_da_chave
from app.connectors.sqlserver.politicas import ORDEM_KEYSET_CC, TabelaRecusada, politica
from app.core import recursos
from app.core.config import Settings, get_settings
from app.models.camadas import RegistroBronze
from app.models.controle import Agendamento, CheckpointCarga, Execucao, Log, Parametro
from app.services import agenda
from app.services import carga_completa as ccomp
from app.services import carga_divida_cc as dcc

USUARIO = "zzjan-janela@teste"
TABELA = "Divida_Conta_Corrente"
AGORA = datetime(2026, 11, 30, 8, 0, tzinfo=UTC)  # 05:00 em America/Sao_Paulo


class OperationalError(Exception):
    """Imita o erro do driver (número no primeiro argumento). Não é o pymssql de verdade."""


def _conector():
    return SqlServerConnector(ConfigSqlServer(None, 1433, "x", None, None, 5, 1000))


def _cc(quando: datetime, sequencia: int, codi: str, ano: int = 2020) -> dict:
    return {
        "Data_Movimentacao": quando, "Sequencia": sequencia, "CODI": codi, "SEQU": "00", "ANO": ano,
        "Vr_Pago": 1.0, "Compo": "D",
    }


def _divida() -> dict:
    return {
        "CODI": "ZZJAN-DIV", "SEQU": "00", "ANO": 2024, "Nr_Carne": 1, "Cod_Nat": 1,
        "DT_INSCR": datetime(2024, 3, 1), "DT_VENC": datetime(2024, 12, 20), "VR_ORIGEM": 1.0,
        "VR_TOTA_DIVI": 1.0, "VR_PAGO_TOTAL": 0.0, "STATUS": "A", "SITUACAO": 1, "DT_PAGAMENTO": None,
        "Data_Extincao": None, "QTDE_PROTESTO": 0, "NR_PROC": None, "DT_CALCULO": datetime(2026, 10, 1),
        "COMPO": "D",
    }


class Origem:
    """Origem em memória. Monta o SQL de verdade (para acusar COUNT) e filtra a lista fictícia."""

    def __init__(self, linhas: dict[str, list[dict]], falhas: int = 0, gate=None, started=None):
        self.linhas = linhas
        self.falhas = falhas
        self.gate = gate
        self.started = started
        self.chamadas: list[dict] = []
        self.sqls: list[str] = []
        self.tentativas = 0
        self.aberturas = 0
        self.vistas: list[tuple] = []
        self.extra = False
        self._bloqueou = False

    def abrir(self):
        self.aberturas += 1
        return SimpleNamespace(close=lambda: None)

    def assinatura(self, conn, tabela, pol, campo):
        if tabela == TABELA:
            return [None, "indisponivel"]
        return [1, "2026-10-01"]

    def ler_pagina(self, conn, tabela, pol, ordem, ultima, limite, desde=None, alinhada=False, ate=None):
        self.chamadas.append({"tabela": tabela, "ultima": ultima, "desde": desde, "ate": ate, "limite": limite})
        con = _conector()
        if alinhada:
            sql, _params = con.montar_pagina_alinhada(pol, tabela, ordem, limite, ultima, desde=desde, ate=ate)
        else:
            sql, _params = con.montar_pagina(pol, tabela, ordem, limite, ultima, desde=desde)
        self.sqls.append(sql)
        assert "COUNT" not in sql.upper(), sql
        if self.gate is not None and tabela == TABELA and not self._bloqueou:
            self._bloqueou = True
            self.started.set()
            assert self.gate.wait(15)
        if self.falhas and tabela == TABELA:
            self.falhas -= 1
            self.tentativas += 1
            raise OperationalError(20047, b"DBPROCESS is dead or not enabled")
        self.tentativas += 1
        if self._bloqueou and tabela == TABELA and self.tentativas > 1:
            self.extra = True
        linhas = list(self.linhas.get(tabela, []))
        linhas.sort(key=lambda r: tuple(r[c] for c in ordem))
        if ultima is not None:
            linhas = [r for r in linhas if depois_da_chave(ultima, tuple(r[c] for c in ordem))]
        if desde is not None and ultima is None:
            linhas = [r for r in linhas if r[desde[0]] >= desde[1]]
        if ate is not None:
            linhas = [r for r in linhas if r[ate[0]] < ate[1]]
        pagina = linhas[:limite]
        self.vistas.extend(tuple(r[c] for c in ordem) for r in pagina)
        return pagina


@pytest.fixture
def ctx(db, monkeypatch):
    monkeypatch.setenv("CARGA_COMPLETA_LOTE", "2")
    monkeypatch.setenv("CARGA_COMPLETA_PAUSA_MS", "0")
    monkeypatch.setattr(recursos, "disco", lambda: recursos.Uso(total=100, livre=50))
    real_inicio = dcc.inicio_janela
    monkeypatch.setattr(dcc, "inicio_janela", lambda agora=None: real_inicio(agora or AGORA))

    class _Relogio(datetime):
        """O ponto de partida da histórica chama datetime.now. Sem este relógio, um dia depois de AGORA
        trata o cursor da incremental (dentro da janela congelada) como anterior à janela real."""

        @classmethod
        def now(cls, tz=None):
            return AGORA if tz is None else AGORA.astimezone(tz)

    monkeypatch.setattr(dcc, "datetime", _Relogio)
    get_settings.cache_clear()
    real = ccomp.motivo_bloqueio
    monkeypatch.setattr(ccomp, "motivo_bloqueio", lambda banco, conector: None if conector == "divida" else real(banco, conector))
    camadas: list[str | None] = []

    def rapida(banco, ex, conector, sistema, pode_pular=True, parcial_ate=None):
        camadas.append(ex.modo)
        ccomp._finaliza(banco, ex, "sucesso", f"camadas-teste modo={ex.modo}")

    monkeypatch.setattr(ccomp, "_camadas", rapida)
    antes = db.scalar(select(func.max(Execucao.id))) or 0
    cp = db.scalar(select(CheckpointCarga).where(
        CheckpointCarga.sistema == "DIVIDA", CheckpointCarga.tabela == TABELA))
    foto_cp = None if cp is None else {
        "ultima_chave": cp.ultima_chave, "backfill": cp.backfill, "posicao": cp.posicao,
        "concluida": cp.concluida, "execucao_id": cp.execucao_id,
    }
    agendas = {}
    for nome in ("divida", "financeiro"):
        ag = db.scalar(select(Agendamento).where(Agendamento.conector == nome))
        agendas[nome] = {c: getattr(ag, c) for c in (
            "ativo", "ultima_data", "tentativas", "proxima_tentativa_em", "ultimo_status", "ultima_mensagem",
            "ultima_execucao_id", "ultimo_inicio_em", "ultimo_fim_em", "assinatura_origem", "ultima_completa_em",
            "forcar")}
    box = SimpleNamespace(camadas=camadas, antes=antes)

    def ligar(fake: Origem) -> None:
        def sincrono(ex_id, conector, trava, somente_camadas=False, parcial=False):
            ccomp.rodar(ex_id, conector, trava, leitor=fake, somente_camadas=somente_camadas, parcial=parcial)
        monkeypatch.setattr(ccomp, "disparar", sincrono)

    box.ligar = ligar
    yield box
    db.rollback()
    for nome, foto in agendas.items():
        ag = db.scalar(select(Agendamento).where(Agendamento.conector == nome))
        for campo, valor in foto.items():
            setattr(ag, campo, valor)
    db.execute(delete(Parametro).where(Parametro.chave == dcc.CHAVE_CEDER))
    db.execute(delete(RegistroBronze).where(RegistroBronze.id_origem.like("ZZJAN%")))
    ids = list(db.scalars(select(Execucao.id).where(Execucao.id > antes, Execucao.sistema == "DIVIDA")))
    if ids:
        db.execute(delete(Log).where(Log.execucao_id.in_(ids)))
        db.execute(delete(RegistroBronze).where(RegistroBronze.execucao_id.in_(ids)))
    cp = db.scalar(select(CheckpointCarga).where(
        CheckpointCarga.sistema == "DIVIDA", CheckpointCarga.tabela == TABELA))
    if cp is not None:
        if foto_cp is None:
            db.delete(cp)
        else:
            for campo, valor in foto_cp.items():
                setattr(cp, campo, valor)
    db.commit()
    if ids:
        db.execute(delete(Execucao).where(Execucao.id.in_(ids)))
        db.commit()
    get_settings.cache_clear()


def _semear(db, quando: datetime = datetime(2020, 8, 10)) -> None:
    ex = Execucao(tipo="carga_completa_conector", sistema="DIVIDA", status="sucesso", usuario=USUARIO, modo="incremental")
    db.add(ex)
    db.flush()
    dados = {
        "Data_Movimentacao": quando.isoformat(), "Sequencia": 1, "CODI": "ZZJAN-SEED", "SEQU": "00", "ANO": 2020,
        "Vr_Pago": 1.0, "Compo": "D",
    }
    db.add(RegistroBronze(
        sistema_origem="DIVIDA", tabela=TABELA, id_origem="ZZJAN-SEED-2020-08-10", dados=dados,
        hash=hash_registro(dados), execucao_id=ex.id, atualizado_origem_em=quando.replace(tzinfo=UTC),
        ambiente_origem="producao"))
    db.commit()


def _ids(db) -> list[str]:
    return list(db.scalars(select(RegistroBronze.id_origem).where(
        RegistroBronze.sistema_origem == "DIVIDA", RegistroBronze.tabela == TABELA,
        RegistroBronze.id_origem.like("ZZJAN%"))))


def _logs(db, ex_id: int) -> str:
    db.expire_all()
    return "\n".join(db.scalars(select(Log.mensagem).where(Log.execucao_id == ex_id)))


def test_env_invalido_cai_no_padrao_e_nao_impede_a_subida(monkeypatch):
    for bruto, esperado in (("abc", 7), ("0", 7), ("", 7), ("400", 7), ("14", 14)):
        monkeypatch.setenv("DIVIDA_CC_JANELA_DIAS", bruto)
        assert Settings().divida_cc_janela_dias == esperado
    monkeypatch.setenv("DIVIDA_CC_HISTORICA_TETO_H", "0")
    monkeypatch.setenv("DIVIDA_CC_HISTORICA_MAX_LINHAS", "nao")
    assert Settings().divida_cc_historica_teto_h == 4
    assert Settings().divida_cc_historica_max_linhas == 500_000
    monkeypatch.setenv("DIVIDA_CC_HISTORICA_HABILITADA", "não")
    assert Settings().divida_cc_historica_habilitada is False
    monkeypatch.setenv("DIVIDA_CC_HISTORICA_HABILITADA", "")
    assert Settings().divida_cc_historica_habilitada is True


def test_pagina_da_fatia_nao_tem_count():
    con = _conector()
    pol = politica("DIVIDA")
    assert con.assinatura(None, TABELA, pol, "Data_Movimentacao") == [None, "indisponivel"]
    with pytest.raises(TabelaRecusada):
        con.montar_assinatura(pol, TABELA, "Data_Movimentacao")
    cursor = (datetime(2020, 8, 10), 1, "ZZJAN-SEED", "00", 2020)
    sql, params = con.montar_pagina_alinhada(
        pol, TABELA, ORDEM_KEYSET_CC, 100, ultima=cursor, ate=("Data_Movimentacao", datetime(2020, 9, 1)))
    assert "COUNT" not in sql.upper()
    assert "DISTINCT" not in sql.upper()
    assert sql.count("< CONVERT(datetime, %s, 126)") == 5
    assert any(isinstance(p, str) and p.startswith("2020-09-01") for p in params)
    assert not any(isinstance(p, str) and p.startswith("1995") for p in params)
    primeira, _ = con.montar_pagina_alinhada(
        pol, TABELA, ORDEM_KEYSET_CC, 100, ultima=None,
        desde=("Data_Movimentacao", datetime(2026, 11, 23)), ate=("Data_Movimentacao", datetime(2026, 12, 1)))
    assert "COUNT" not in primeira.upper() and ">=" in primeira and "< CONVERT(datetime, %s, 126)" in primeira


def test_incremental_com_bronze_antiga_respeita_a_janela(ctx, db):
    _semear(db)
    inicio = dcc.inicio_janela()
    fake = Origem({
        "Divida": [_divida()],
        TABELA: [
            _cc(datetime(1995, 1, 1), 1, "ZZJAN1995", 1995),
            _cc(datetime(2020, 8, 11), 1, "ZZJAN2020"),
            _cc(inicio + timedelta(hours=12), 1, "ZZJAN-JAN", inicio.year),
        ],
    })
    ctx.ligar(fake)
    ex = ccomp.iniciar(db, USUARIO, "divida", modo="incremental")
    db.expire_all()
    ex = db.get(Execucao, ex.id)
    assert ex.status == "sucesso", ex.mensagem
    assert ex.modo == "incremental"
    cc = [c for c in fake.chamadas if c["tabela"] == TABELA]
    assert cc and all(c["desde"][0] == "Data_Movimentacao" and c["desde"][1] == inicio for c in cc)
    assert all(c["ate"] is None for c in cc)
    assert all("COUNT" not in s.upper() for s in fake.sqls)
    vistos = {v[2] for v in fake.vistas}
    assert "ZZJAN1995" not in vistos and "ZZJAN2020" not in vistos and "ZZJAN-JAN" in vistos
    ids = _ids(db)
    assert "ZZJAN1995" not in "".join(ids) and any(i.startswith("ZZJAN-JAN") for i in ids)
    texto = _logs(db, ex.id)
    assert "não relê o histórico" in texto and "encaminhada à carga histórica" in texto
    cp = db.scalar(select(CheckpointCarga).where(CheckpointCarga.sistema == "DIVIDA", CheckpointCarga.tabela == TABELA))
    assert cp.backfill["concluido"] is False and cp.backfill.get("encaminhada_em")
    assert "historica" not in ctx.camadas


def test_fatia_retomada_nao_duplica_e_nao_volta_a_1995(ctx, db, monkeypatch):
    monkeypatch.setenv("DIVIDA_CC_HISTORICA_MAX_LINHAS", "2")
    get_settings.cache_clear()
    _semear(db)
    fake = Origem({TABELA: [
        _cc(datetime(1995, 1, 1), 1, "ZZJAN1995", 1995),
        _cc(datetime(2020, 8, 11), 2, "ZZJAN2020"),
        _cc(datetime(2020, 8, 12), 3, "ZZJAN2020"),
        _cc(datetime(2020, 8, 13), 4, "ZZJAN2020"),
        _cc(datetime(2020, 8, 14), 5, "ZZJAN2020"),
    ]})
    ctx.ligar(fake)
    ex1 = ccomp.iniciar(db, USUARIO, "divida", modo="historica")
    db.expire_all()
    ex1 = db.get(Execucao, ex1.id)
    assert ex1.status == "parcial", ex1.mensagem
    assert ex1.modo == "historica"
    assert "historica" not in ctx.camadas
    cp = db.scalar(select(CheckpointCarga).where(CheckpointCarga.sistema == "DIVIDA", CheckpointCarga.tabela == TABELA))
    cursor1 = ccomp.abre_cursor("DIVIDA", TABELA, cp.backfill["cursor"])
    assert cursor1[0] == datetime(2020, 8, 12)
    assert cp.ultima_chave == cp.backfill["cursor"]
    assert cp.concluida is False
    ids1 = _ids(db)
    assert len(ids1) == len(set(ids1)) == 3  # semente + duas linhas; 1995 ficou de fora
    assert not any("ZZJAN1995" in i for i in ids1)
    vistas1 = list(fake.vistas)
    fake.vistas.clear()
    ex2 = ccomp.iniciar(db, USUARIO, "divida", modo="historica")
    db.expire_all()
    ex2 = db.get(Execucao, ex2.id)
    assert ex2.status == "parcial", ex2.mensagem
    assert fake.chamadas[-1]["ultima"][0] >= datetime(2020, 8, 12)
    assert all(v[0] > datetime(2020, 8, 12) for v in fake.vistas)
    assert not any(v[0].year == 1995 for v in vistas1 + fake.vistas)
    ids2 = _ids(db)
    assert len(ids2) == len(set(ids2)) == 5
    assert set(ids1) <= set(ids2)
    cp = db.scalar(select(CheckpointCarga).where(CheckpointCarga.sistema == "DIVIDA", CheckpointCarga.tabela == TABELA))
    assert ccomp.abre_cursor("DIVIDA", TABELA, cp.ultima_chave)[0] == datetime(2020, 8, 14)
    assert all("COUNT" not in s.upper() for s in fake.sqls)
    assert all(v[0].year == 2020 for v in vistas1 + fake.vistas)


def test_queda_20047_tres_tentativas_e_pausada(ctx, db):
    _semear(db)
    fake = Origem({TABELA: [_cc(datetime(2020, 8, 11), 2, "ZZJAN2020")]}, falhas=3)
    ctx.ligar(fake)
    ex = ccomp.iniciar(db, USUARIO, "divida", modo="historica")
    db.expire_all()
    ex = db.get(Execucao, ex.id)
    assert ex.status == "pausada", ex.mensagem
    assert ex.status != "falha"
    assert ex.pausa_motivo == "queda_origem_20047"
    assert fake.tentativas == 3
    assert fake.aberturas == 3
    texto = _logs(db, ex.id)
    assert "tentativa 1 de 3" in texto and "tentativa 3 de 3" in texto
    assert len(_ids(db)) == 1  # só a semente; o lote que caiu não foi gravado
    assert all("COUNT" not in s.upper() for s in fake.sqls)


def test_queda_20047_na_terceira_grava_o_lote_uma_vez(ctx, db, monkeypatch):
    monkeypatch.setenv("DIVIDA_CC_HISTORICA_MAX_LINHAS", "2")
    get_settings.cache_clear()
    _semear(db)
    fake = Origem({TABELA: [
        _cc(datetime(2020, 8, 11), 2, "ZZJAN2020"),
        _cc(datetime(2020, 8, 12), 3, "ZZJAN2020"),
    ]}, falhas=2)
    ctx.ligar(fake)
    ex = ccomp.iniciar(db, USUARIO, "divida", modo="historica")
    db.expire_all()
    ex = db.get(Execucao, ex.id)
    assert ex.status == "parcial", ex.mensagem
    assert ex.status != "falha"
    assert fake.tentativas == 3
    ids = _ids(db)
    assert len(ids) == len(set(ids)) == 3


def test_outro_erro_de_conexao_continua_falha(ctx, db):
    _semear(db)

    class OrigemErro(Origem):
        def ler_pagina(self, *args, **kwargs):
            self.tentativas += 1
            raise OperationalError(208, b"Invalid object name")

    fake = OrigemErro({})
    ctx.ligar(fake)
    ex = ccomp.iniciar(db, USUARIO, "divida", modo="historica")
    db.expire_all()
    ex = db.get(Execucao, ex.id)
    assert ex.status == "falha"
    assert fake.tentativas == 1


def test_teto_de_horas_para_sem_ler_alem(ctx, db, monkeypatch):
    monkeypatch.setattr(dcc, "teto_horas", lambda: 0)
    _semear(db)
    fake = Origem({TABELA: [_cc(datetime(2020, 8, 11), 2, "ZZJAN2020")]})
    ctx.ligar(fake)
    ex = ccomp.iniciar(db, USUARIO, "divida", modo="historica")
    db.expire_all()
    ex = db.get(Execucao, ex.id)
    assert ex.status == "parcial", ex.mensagem
    assert "teto" in (ex.mensagem or "")
    assert fake.chamadas == []
    assert len(_ids(db)) == 1


def test_historica_na_janela_reconstroi_camadas_uma_vez(ctx, db):
    inicio = dcc.inicio_janela()
    fake = Origem({TABELA: [_cc(inicio - timedelta(days=1), 1, "ZZJAN-FIM", inicio.year)]})
    ctx.ligar(fake)
    ex = ccomp.iniciar(db, USUARIO, "divida", modo="historica")
    db.expire_all()
    ex = db.get(Execucao, ex.id)
    assert ex.status == "sucesso", ex.mensagem
    assert ctx.camadas == ["historica"]
    cp = db.scalar(select(CheckpointCarga).where(CheckpointCarga.sistema == "DIVIDA", CheckpointCarga.tabela == TABELA))
    assert cp.backfill["concluido"] is True
    assert dcc.pendente(db) is False
    ex2 = ccomp.iniciar(db, USUARIO, "divida", modo="historica")
    db.expire_all()
    ex2 = db.get(Execucao, ex2.id)
    assert ex2.status == "sucesso"
    assert ctx.camadas == ["historica"]  # a segunda não relê nem reconstrói
    assert len(fake.chamadas) == 1


def test_agenda_incremental_nao_fica_bloqueada_pela_historica(ctx, db, monkeypatch):
    monkeypatch.setenv("DIVIDA_CC_HISTORICA_MAX_LINHAS", "2")
    get_settings.cache_clear()
    _semear(db)
    inicio = dcc.inicio_janela(AGORA)
    fake = Origem({
        "Divida": [_divida()],
        TABELA: [
            _cc(datetime(1995, 6, 1), 1, "ZZJAN1995", 1995),
            _cc(datetime(2020, 8, 11), 2, "ZZJAN2020"),
            _cc(datetime(2020, 8, 12), 3, "ZZJAN2020"),
            _cc(datetime(2020, 8, 13), 4, "ZZJAN2020"),
            _cc(datetime(2020, 8, 14), 5, "ZZJAN2020"),
            _cc(inicio + timedelta(hours=3), 1, "ZZJAN-JAN", inicio.year),
        ],
    })
    ctx.ligar(fake)
    for nome in ("divida", "financeiro"):
        ag = db.scalar(select(Agendamento).where(Agendamento.conector == nome))
        ag.ativo = True
        ag.ultima_data = None
        ag.forcar = False
        ag.proxima_tentativa_em = None
    db.commit()
    feitos = agenda.ciclo(db, AGORA, leitores={"divida": fake})
    assert ("divida", "sucesso") in feitos
    assert ("financeiro", "bloqueada") in feitos
    assert feitos.index(("divida", "sucesso")) < feitos.index(("financeiro", "bloqueada"))
    assert "demorada" not in {s for _c, s in feitos}
    db.expire_all()
    ag = db.scalar(select(Agendamento).where(Agendamento.conector == "divida"))
    assert ag.ultimo_status == "sucesso"
    assert "demorada" not in (ag.ultima_mensagem or "")
    modos = dict(db.execute(select(Execucao.modo, Execucao.status).where(
        Execucao.id > ctx.antes, Execucao.sistema == "DIVIDA")).all())
    assert modos.get("incremental") == "sucesso"
    assert modos.get("historica") == "parcial"
    inc_id = ag.ultima_execucao_id
    assert db.get(Execucao, inc_id).modo == "incremental"
    assert not any(v[2] == "ZZJAN1995" for v in fake.vistas)
    janela = [c for c in fake.chamadas if c["tabela"] == TABELA and c["desde"] and c["ate"] is None]
    assert janela and all(c["desde"][1] == inicio for c in janela)
    segundo = agenda.ciclo(db, AGORA + timedelta(days=1), leitores={"divida": fake})
    assert ("divida", "sucesso") in segundo
    assert "demorada" not in {s for _c, s in segundo}
    db.expire_all()
    ag = db.scalar(select(Agendamento).where(Agendamento.conector == "divida"))
    assert ag.ultimo_status == "sucesso"


def test_historica_cede_a_vez_no_lote_seguinte(ctx, db, monkeypatch):
    gate, started = threading.Event(), threading.Event()
    fake = Origem({TABELA: [
        _cc(datetime(2020, 8, 10), 1, "ZZJAN-CEDE"),
        _cc(datetime(2020, 8, 11), 2, "ZZJAN-CEDE"),
    ]}, gate=gate, started=started)

    def no_meio(ex_id, conector, trava, somente_camadas=False, parcial=False):
        threading.Thread(
            target=ccomp.rodar, args=(ex_id, conector, trava),
            kwargs={"leitor": fake, "somente_camadas": somente_camadas, "parcial": parcial},
            daemon=True, name="zzjan-historica").start()

    monkeypatch.setattr(ccomp, "disparar", no_meio)
    try:
        ex = ccomp.iniciar(db, USUARIO, "divida", modo="historica")
        assert started.wait(10), "a fatia não chegou a ler a origem"
        dcc._gravar_cessao(db, ex.id)
        gate.set()
        visto = None
        for _ in range(50):
            db.expire_all()
            visto = db.get(Execucao, ex.id)
            if visto is not None and visto.status != "em_andamento":
                break
            threading.Event().wait(0.1)
        assert visto is not None and visto.status == "parcial", None if visto is None else visto.mensagem
        assert "cedeu" in (visto.mensagem or "")
        assert fake.extra is False
        assert len([c for c in fake.chamadas if c["tabela"] == TABELA]) == 1
    finally:
        gate.set()


def test_modo_da_vez_da_divida_e_sempre_incremental(monkeypatch):
    monkeypatch.setenv("AGENDA_COMPLETA_DIAS", "30")
    get_settings.cache_clear()
    ag = Agendamento(conector="divida", horario="04:30", ativo=True, ordem=4)
    assert agenda.modo_da_vez(ag, AGORA) == "incremental"
    outro = Agendamento(conector="iptu", horario="04:00", ativo=True, ordem=3)
    assert agenda.modo_da_vez(outro, AGORA) == "completa"


def test_rota_historica_so_para_a_divida(client, tokens):
    assert client.post("/api/conectores/iptu/historica", headers=tokens["admin"]).status_code == 404
    assert client.post("/api/conectores/divida/historica", headers=tokens["operador"]).status_code == 403

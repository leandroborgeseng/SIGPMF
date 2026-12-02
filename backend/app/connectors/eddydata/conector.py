"""Leitor Eddydata para a carga genérica. Só GET, pela allowlist do cliente.

A carga pede uma página por vez, a partir da página 1: 0 e 1 devolvem os mesmos
itens. A parada usa totalPages, last e o tamanho real de content.
numberOfElements é o total geral. O id do exercício sai do mapa anunciado pela
API (relations=exercicio); não é o ano. Unidade e favorecido já saem sem PII.
"""
import logging
import re
import time
from collections.abc import Callable
from datetime import date
from typing import Any

import httpx

from app.connectors.eddydata.cliente import (
    ClienteEddydata,
    EddydataDesabilitado,
    ErroConfiguracao,
    ErroEddydata,
    OperacaoProibida,
)
from app.connectors.eddydata.config import ConfigEddydata
from app.connectors.eddydata.prata import (
    Achados,
    absorve,
    avisos_esquema,
    estado_pagina,
    exercicios_no_intervalo,
    projeta,
)
from app.connectors.eddydata.recursos import (
    CAMPO_INCREMENTAL,
    COLUNAS_BRONZE,
    COLUNAS_ESPERADAS,
    ESCOPO_OBRIGATORIO,
    IGNORADOS,
    RECURSOS_APOIO,
    RELATIONS,
    SEM_ESCOPO,
)

_PROIBIDO_SEM_ESCOPO = ("orgao.id", "exercicio.id", "orgao_id", "exercicio_id")

log = logging.getLogger("sigpmf.conector.eddydata")

# Itens e estornos não trazem órgão. O filtro que funcionou é o id do pai.
_FILHOS = {
    "reserva-dotacao-itens": ("reservas-dotacao", "reserva.id"),
    "reserva-dotacao-estornos": ("reserva-dotacao-itens", "reserva_item.id"),
}

__all__ = [
    "ConfigEddydata", "EddydataConnector", "EddydataDesabilitado", "ErroConfiguracao", "ErroEddydata",
    "OperacaoProibida",
]


class _Cursor:
    def __init__(self) -> None:
        self.buffer: list[dict] = []
        self.escopo_i = 0
        self.pagina: int | None = None
        self.fim = False


class _Sessao:
    def __init__(self, cliente: ClienteEddydata, hoje: date, atras: int, frente: int):
        self.cliente, self.hoje, self.atras, self.frente = cliente, hoje, atras, frente
        self.ppas: list[int] = []
        self.orgaos: list[int] = []
        self.exercicios: list[int] = []
        self.inicio: int | None = None
        self.pronto = False
        self.cursores: dict[str, _Cursor] = {}
        self.ids: dict[str, list[str]] = {}

    def close(self) -> None:
        self.cliente.fechar()


def _id_item(item) -> str | None:
    if not isinstance(item, dict):
        return None
    ident = item.get("id")
    if isinstance(ident, bool) or ident is None:
        return None
    if isinstance(ident, int):
        return str(ident)
    if isinstance(ident, str) and ident.strip().isdigit():
        return str(int(ident.strip()))
    return None


def _sem_pii(no: Any) -> Any:
    from app.connectors.eddydata.prata import chave_pii
    if isinstance(no, list):
        return [_sem_pii(x) for x in no]
    if isinstance(no, dict):
        return {k: _sem_pii(v) for k, v in no.items() if not chave_pii(str(k))}
    return no


class EddydataConnector:
    def __init__(self, config: ConfigEddydata | None = None, nome: str = "eddydata",
                 transporte: httpx.BaseTransport | None = None, esperar: Callable[[float], None] = time.sleep,
                 relogio: Callable[[], float] = time.monotonic, relogio_epoch: Callable[[], float] = time.time,
                 hoje: date | None = None):
        self.config = config or ConfigEddydata.do_ambiente()
        self.nome = nome
        self.transporte, self.dormir = transporte, esperar
        self.relogio, self.relogio_epoch = relogio, relogio_epoch
        self.hoje = hoje or date.today()
        self.ultima_parcial = None
        self.avisos_esquema: list[str] = []
        self.ignorados: list[str] = []
        self._cache: tuple[list[int], list[int], list[int]] | None = None
        self._inicio: int | None = None

    def __repr__(self) -> str:
        return f"EddydataConnector({self.config!r})"

    def abrir(self) -> _Sessao:
        if not self.config.habilitado:
            raise EddydataDesabilitado(self.config.motivo_desligado())
        s = _Sessao(ClienteEddydata(self.config, transport=self.transporte, relogio=self.relogio,
                                    dormir=self.dormir, relogio_epoch=self.relogio_epoch),
                    self.hoje, self.config.exercicios_atras, self.config.exercicios_frente)
        if self._cache is not None:
            s.ppas, s.orgaos, s.exercicios = self._cache
            s.inicio, s.pronto = self._inicio, True
        return s

    def _checa_tabela(self, tabela: str) -> str:
        nome = str(tabela).split(".")[-1]
        if nome not in COLUNAS_BRONZE:
            raise OperacaoProibida("recurso fora da allowlist")
        return nome

    def motivo_ignorado(self, tabela: str) -> str | None:
        return IGNORADOS.get(str(tabela).split(".")[-1])

    def _recusa_escopo_proibido(self, recurso: str, params: dict) -> None:
        if recurso not in SEM_ESCOPO:
            return
        if any(k in params for k in _PROIBIDO_SEM_ESCOPO):
            raise OperacaoProibida("escopo proibido neste recurso")

    def _escopos(self, conn: _Sessao, recurso: str) -> list[dict]:
        if recurso in IGNORADOS:
            return []
        if recurso in _FILHOS:
            pai, chave = _FILHOS[recurso]
            return [{chave: i} for i in self._coletar_ids(conn, pai)]
        if recurso in SEM_ESCOPO:
            return [{}]
        obr = ESCOPO_OBRIGATORIO.get(recurso)
        if not obr:
            raise ErroConfiguracao("recurso sem classificação de escopo")
        if obr == ("ppa.id",):
            pares = [{"ppa.id": str(i)} for i in conn.ppas]
        elif obr == ("orgao.id",):
            pares = [{"orgao.id": str(o)} for o in conn.orgaos]
        elif obr == ("exercicio.id",):
            # receitas: orgao.id quebra a chamada. Só o exercício.
            pares = [{"exercicio.id": str(e)} for e in conn.exercicios]
        elif "orgao_id" in obr:
            pares = [{"orgao_id": str(o), "exercicio_id": str(e)}
                     for o in conn.orgaos for e in conn.exercicios]
        else:
            pares = [{"orgao.id": str(o), "exercicio.id": str(e)}
                     for o in conn.orgaos for e in conn.exercicios]
        if not pares:
            raise ErroConfiguracao(", ".join(obr))
        return pares

    def _coletar_ids(self, conn: _Sessao, recurso: str) -> list[str]:
        if recurso in conn.ids:
            return conn.ids[recurso]
        rel = RELATIONS.get(recurso)
        vistos: list[str] = []
        ja: set[str] = set()
        for params in self._escopos(conn, recurso):
            if rel:
                params = {**params, "relations": rel}
            for ident in self._varrer_ids(conn, recurso, params):
                if ident not in ja:
                    ja.add(ident)
                    vistos.append(ident)
        conn.ids[recurso] = vistos
        return vistos

    def _varrer_ids(self, conn: _Sessao, recurso: str, params: dict) -> list[str]:
        limite = self.config.limite_pagina
        pagina = 1
        saida: list[str] = []
        for _ in range(500):
            pagina, itens, acabou = self._pagina_api(conn, recurso, params, pagina, limite)
            for item in itens:
                ident = _id_item(item)
                if ident is not None:
                    saida.append(ident)
            if acabou:
                return saida
            pagina += 1
        raise ErroEddydata("Eddydata não encerrou a paginação")

    def _incremental(self, recurso: str, desde) -> dict:
        campo = CAMPO_INCREMENTAL.get(recurso)
        if not campo or not isinstance(desde, tuple) or len(desde) != 2:
            return {}
        nome, valor = desde
        if nome != campo or not isinstance(valor, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", valor):
            return {}
        return {f"{campo}$ge": valor}

    def _pagina_api(self, conn: _Sessao, recurso: str, params: dict, pagina: int | None, limite: int):
        """Página 1 em diante. 0 e 1 devolvem os mesmos itens, então 0 não é pedida."""
        if pagina is None or pagina < 1:
            pagina = 1
        self._recusa_escopo_proibido(recurso, params)
        conn.inicio = self._inicio = 1
        cli = conn.cliente
        corpo = cli.get(cli.caminho_lista(recurso, pagina, limite), params)
        try:
            itens, acabou = estado_pagina(corpo, pagina, limite)
        except ValueError:
            raise ErroEddydata("Eddydata respondeu fora do formato de página") from None
        return pagina, itens, acabou

    def _listar(self, conn: _Sessao, recurso: str, params: dict, achados: Achados) -> None:
        limite = self.config.limite_pagina
        pagina = 1
        for _ in range(500):
            pagina, itens, acabou = self._pagina_api(conn, recurso, params, pagina, limite)
            absorve(achados, recurso, [_sem_pii(x) for x in itens])
            if acabou:
                return
            pagina += 1
        raise ErroEddydata("Eddydata não encerrou a paginação")

    def _amostra_exercicios(self, conn: _Sessao, achados: Achados) -> None:
        """Mapa id→ano via relations=exercicio em reservas recentes. Não chuta o id."""
        if not achados.orgaos:
            return
        limite = min(50, self.config.limite_pagina)
        inicio = f"{conn.hoje.year - conn.atras:04d}-01-01"
        for oid in sorted(achados.orgaos):
            params = {"orgao.id": str(oid), "relations": "exercicio", "data_cadastro$ge": inicio}
            corpo = conn.cliente.get(conn.cliente.caminho_lista("reservas-dotacao", 1, limite), params)
            try:
                itens, _acabou = estado_pagina(corpo, 1, limite)
            except ValueError:
                continue
            absorve(achados, "reservas-dotacao", [_sem_pii(x) for x in itens])

    def _descobrir(self, conn: _Sessao) -> None:
        if conn.pronto:
            return
        achados = Achados()
        for rec in RECURSOS_APOIO:
            self._listar(conn, rec, {}, achados)
        if not achados.orgaos:
            rel = RELATIONS.get("unidades")
            for pid in sorted(achados.ppas):
                params = {"ppa.id": str(pid)}
                if rel:
                    params["relations"] = rel
                self._listar(conn, "unidades", params, achados)
        self._amostra_exercicios(conn, achados)
        conn.ppas = sorted(achados.ppas)
        conn.orgaos = sorted(achados.orgaos)
        conn.exercicios = exercicios_no_intervalo(
            achados.exercicios, conn.hoje, conn.atras, conn.frente)
        conn.pronto = True
        self._cache = (conn.ppas, conn.orgaos, conn.exercicios)
        log.info("EDDYDATA escopo ppas=%d orgaos=%d exercicios=%d", len(conn.ppas), len(conn.orgaos),
                 len(conn.exercicios))

    def ler_pagina(self, conn: _Sessao, tabela: str, politica, ordem, ultima: tuple | None, limite: int,
                   desde=None) -> list[dict]:
        recurso = self._checa_tabela(tabela)
        motivo = IGNORADOS.get(recurso)
        if motivo:
            if motivo not in self.ignorados:
                self.ignorados.append(motivo)
            log.warning("EDDYDATA %s", motivo)
            return []
        self._descobrir(conn)
        cur = conn.cursores.setdefault(recurso, _Cursor())
        extra = self._incremental(recurso, desde)
        escopos = self._escopos(conn, recurso)
        tamanho = self.config.limite_pagina
        pedido = max(int(limite or 1), 1)
        rel = RELATIONS.get(recurso)
        for _ in range(500):
            if len(cur.buffer) >= pedido or cur.fim:
                break
            if cur.escopo_i >= len(escopos):
                cur.fim = True
                break
            params = {**escopos[cur.escopo_i], **extra}
            if rel:
                params["relations"] = rel
            pagina = cur.pagina if cur.pagina is not None else 1
            pagina, itens, acabou = self._pagina_api(conn, recurso, params, pagina, tamanho)
            cur.pagina = pagina
            for item in itens:
                linha = projeta(recurso, item)
                if linha:
                    cur.buffer.append(linha)
            if acabou:
                cur.escopo_i += 1
                cur.pagina = None
                if cur.escopo_i >= len(escopos):
                    cur.fim = True
            else:
                cur.pagina += 1
        out = cur.buffer[:pedido]
        cur.buffer = cur.buffer[pedido:]
        return out

    def _esquema(self, conn: _Sessao, recurso: str) -> None:
        if recurso not in COLUNAS_ESPERADAS:
            return
        corpo = conn.cliente.get(conn.cliente.caminho_estrutura(recurso), {})
        avisos = avisos_esquema(recurso, corpo)
        self.avisos_esquema.extend(f"{recurso}:{a}" for a in avisos)
        if avisos == ["formato"]:
            log.info("EDDYDATA esquema %s fora do formato", recurso)
        elif avisos:
            log.info("EDDYDATA esquema %s coluna ausente: %s", recurso, ",".join(avisos))

    def ler_amostra(self, tabela: str, politica=None, campo_incremental=None, desde=None) -> list[dict]:
        from app.core.config import get_settings
        conn = self.abrir()
        try:
            teto = min(int(get_settings().amostra_limite), self.config.limite_pagina)
            linhas = self.ler_pagina(conn, tabela, politica, ("id",), None, teto)
            self._esquema(conn, self._checa_tabela(tabela))
            return linhas
        finally:
            conn.close()

    def verificar_chave(self, conn, tabela: str, politica, ordem) -> dict:
        self._checa_tabela(tabela)
        return {"total": None, "nulos": 0, "distintas": None}

    def ler_nulos(self, conn, tabela, politica, ordem, limite) -> list:
        return []

    def assinatura(self, conn, tabela: str, politica, campo_incremental) -> list:
        return [None, "indisponivel"]

    def diagnostico(self) -> dict:
        r = self.testar_conexao()
        erro = None if r["ok"] else {"classe": "ErroEddydata", "numero": None, "motivo": r["erro"]}
        return {"ok": r["ok"], "banco": "Eddydata", "erro": erro}

    def testar_conexao(self) -> dict:
        if not self.config.habilitado:
            return {"ok": False, "erro": self.config.motivo_desligado()}
        try:
            s = self.abrir()
            try:
                s.cliente.get(s.cliente.caminho_estrutura("unidades"), {})
            finally:
                s.close()
            return {"ok": True, "erro": None}
        except ErroEddydata as exc:
            return {"ok": False, "erro": str(exc)}

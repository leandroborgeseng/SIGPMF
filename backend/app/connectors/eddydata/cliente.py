"""HTTP da Eddydata, somente GET. A allowlist é checada antes de qualquer rede.

Cabeçalho Authorization: JWT <token>, mais agora (epoch) e codigo bcrypt.
id 0 assina a palavra Infinity com a chave do próprio token. 401 troca a
estratégia uma vez; o segundo 401 é falha de credencial. 500 com a frase de
condição obrigatória não repete.
"""
import base64
import json
import logging
import math
import re
import threading
import time
from collections.abc import Callable
from typing import Any

import bcrypt
import httpx

from app.connectors._certs import contexto_tls
from app.connectors.eddydata.config import ConfigEddydata
from app.connectors.eddydata.prata import chave_pii
from app.connectors.eddydata.recursos import RECURSOS_PERMITIDOS, SEGMENTOS_PROIBIDOS

log = logging.getLogger("sigpmf.conector.eddydata")

_LISTA = re.compile(r"^/api/v1/([^/]+)/([^/]+)/([^/]+)/(\d+)/(\d+)$")
_ESTR = re.compile(r"^/api/v1/([^/]+)/([^/]+)/([^/]+)/estrutura-entidade$")
_UM = re.compile(r"^/api/v1/([^/]+)/([^/]+)/([^/]+)/(\d+)$")
# like e ilike devolvem sempre zero na produção. Ficam de fora.
_OP = re.compile(r"^[A-Za-z][A-Za-z0-9_.]*\$(?:lt|le|gt|ge|ne|in|notIn|bt|null|notNull)$")
_LIKE = re.compile(r"\$(?:like|ilike)$", re.IGNORECASE)
_IDQ = re.compile(r"^[A-Za-z][A-Za-z0-9_.]*\.id$")
_REL = re.compile(r"[A-Za-z0-9_,]{1,200}")
# Igualdade plana. fornecedor_id (não fornecedor.id) e orgao_id/exercicio_id das fichas.
CAMPOS_IGUALDADE = frozenset({
    "id", "ano", "numero", "processo", "cpf_cnpj", "fornecedor_id", "favorecido_id",
    "orgao_id", "exercicio_id", "licitacao_id", "reserva_id", "reserva_item_id",
    "ficha_id", "contrato_id",
})


class ErroEddydata(RuntimeError):
    def __init__(self, mensagem: str, status: int | None = None):
        super().__init__(mensagem)
        self.status = status


class OperacaoProibida(ErroEddydata):
    pass


class FalhaCredencial(ErroEddydata):
    pass


class FalhaRede(ErroEddydata):
    pass


class ErroConfiguracao(ErroEddydata):
    def __init__(self, filtros: str):
        self.filtros = filtros
        super().__init__(
            "Condições obrigatórias não satisfeitas para essa chamada "
            f"({filtros}). A chamada não será repetida."
        )


class EddydataDesabilitado(ErroEddydata):
    pass


def _partes(caminho: str) -> list[str]:
    return [p for p in caminho.split("?")[0].split("/") if p]


def _segmento_proibido(partes: list[str]) -> str | None:
    for p in partes:
        pl = p.casefold()
        for w in SEGMENTOS_PROIBIDOS:
            if pl == w or pl.startswith(w + "-") or pl.startswith(w + "_"):
                return w
    return None


def checa_operacao(metodo: str, caminho: str, *, subdominio: str, cidade: str) -> str:
    """Devolve o caminho aceito. Qualquer outro caso levanta OperacaoProibida sem rede."""
    if "?" in caminho or not caminho.startswith("/"):
        raise OperacaoProibida("caminho fora da allowlist")
    if _segmento_proibido(_partes(caminho)):
        raise OperacaoProibida("caminho fora da allowlist")
    if metodo.upper() != "GET":
        raise OperacaoProibida("caminho fora da allowlist")
    bruto = caminho.split("?")[0]
    m = _LISTA.match(bruto) or _ESTR.match(bruto) or _UM.match(bruto)
    if m is None:
        raise OperacaoProibida("caminho fora da allowlist")
    sub, cid, recurso = m.group(1), m.group(2), m.group(3)
    if sub != subdominio or cid != cidade or recurso not in RECURSOS_PERMITIDOS:
        raise OperacaoProibida("caminho fora da allowlist")
    if _LISTA.match(bruto):
        pagina, limite = int(m.group(4)), int(m.group(5))
        if pagina < 0 or not 1 <= limite <= 1000:
            raise OperacaoProibida("caminho fora da allowlist")
    return bruto


def _cnpj_digitos(valor) -> str:
    """CNPJ só entra por igualdade, e só com 14 dígitos. Máscara vira dígito; CPF não entra."""
    if valor is None or isinstance(valor, (dict, list, bool)):
        raise OperacaoProibida("consulta fora da allowlist")
    digitos = re.sub(r"\D", "", str(valor))
    if len(digitos) != 14:
        raise OperacaoProibida("consulta fora da allowlist")
    return digitos


def checa_query(params: dict | None) -> dict:
    """Igualdade, campo.id, $in e os outros $op menos like/ilike. Nunca CPF.

    cpf_cnpj só passa com 14 dígitos. Com máscara a API devolve zero, então a
    máscara é tirada antes da rede.
    """
    if not params:
        return {}
    limpo = {}
    for k, v in params.items():
        if not isinstance(k, str) or _LIKE.search(k):
            raise OperacaoProibida("consulta fora da allowlist")
        if k == "cpf_cnpj":
            v = _cnpj_digitos(v)
        elif chave_pii(k) or _onze_digitos(v):
            raise OperacaoProibida("consulta fora da allowlist")
        if k == "relations":
            if not isinstance(v, str) or not _REL.fullmatch(v):
                raise OperacaoProibida("consulta fora da allowlist")
        elif _IDQ.match(k) or _OP.match(k) or k in CAMPOS_IGUALDADE:
            if v is None or isinstance(v, (dict, list)) or isinstance(v, bool):
                raise OperacaoProibida("consulta fora da allowlist")
        else:
            raise OperacaoProibida("consulta fora da allowlist")
        limpo[k] = v
    return limpo


def _onze_digitos(valor) -> bool:
    return len(re.sub(r"\D", "", "" if valor is None else str(valor))) == 11


def caminho_modelo(caminho: str) -> str:
    bruto = caminho.split("?")[0]
    for rx, cauda in ((_LISTA, "{pagina}/{limite}"), (_ESTR, "estrutura-entidade"), (_UM, "{id}")):
        m = rx.match(bruto)
        if m:
            return f"/api/v1/{{subdominio}}/{{cidade}}/{m.group(3)}/{cauda}"
    return "/api/v1/{recurso}"


def le_payload(token: str) -> dict:
    partes = token.split(".")
    if len(partes) < 2 or not partes[1]:
        raise FalhaCredencial("Token Eddydata ilegível.")
    miolo = partes[1]
    try:
        bruto = base64.urlsafe_b64decode(miolo + "=" * (-len(miolo) % 4))
        dados = json.loads(bruto.decode("utf-8"))
    except Exception:
        raise FalhaCredencial("Token Eddydata ilegível.") from None
    if not isinstance(dados, dict):
        raise FalhaCredencial("Token Eddydata ilegível.")
    return dados


def _fixed0(n: float) -> str:
    if n >= 0:
        return str(math.floor(n + 0.5))
    return str(math.ceil(n - 0.5))


def _filtros_config(resposta: httpx.Response) -> str | None:
    try:
        cru = resposta.text or ""
    except Exception:
        return None
    if "satisfeitas" not in cru.casefold():
        return None
    vistos: list[str] = []
    for trecho in re.findall(r"\(([^)]*)\)", cru):
        for c in re.findall(r"[A-Za-z_][A-Za-z0-9_.]*", trecho):
            # O 500 das fichas cita orgao_id,exercicio_id — sem ponto.
            if c not in vistos:
                vistos.append(c)
    return ", ".join(vistos) if vistos else "filtro obrigatório"


class _Throttle:
    def __init__(self, req_por_s: float, relogio: Callable[[], float], dormir: Callable[[float], None]):
        self.intervalo, self.relogio, self.dormir = 1.0 / req_por_s, relogio, dormir
        self.proximo = 0.0
        self.trava = threading.Lock()

    def espera(self) -> None:
        with self.trava:
            agora = self.relogio()
            if agora < self.proximo:
                self.dormir(self.proximo - agora)
                agora = self.proximo
            self.proximo = agora + self.intervalo


class ClienteEddydata:
    def __init__(self, config: ConfigEddydata | None = None, transport: httpx.BaseTransport | None = None,
                 relogio: Callable[[], float] = time.monotonic, dormir: Callable[[float], None] = time.sleep,
                 relogio_epoch: Callable[[], float] = time.time):
        self.config = config or ConfigEddydata.do_ambiente()
        if not self.config.habilitado:
            raise EddydataDesabilitado(self.config.motivo_desligado())
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("httpcore").setLevel(logging.WARNING)
        par = self.config.par_ativo()
        assert par is not None
        self.rotulo, self.base_url, self.sub = par
        self.cidade = self.config.cidade
        self.relogio, self.dormir, self.relogio_epoch = relogio, dormir, relogio_epoch
        self._memoria: str | None = None
        self._throttle = _Throttle(self.config.req_por_s, relogio, dormir)
        self.chamadas = 0
        self._http = httpx.Client(
            base_url=self.base_url, timeout=self.config.timeout_s, transport=transport,
            follow_redirects=False, verify=contexto_tls(), headers={"Accept": "application/json"},
        )

    def __repr__(self) -> str:
        return f"ClienteEddydata({self.config!r})"

    def fechar(self) -> None:
        self._http.close()

    def caminho_lista(self, recurso: str, pagina: int, limite: int) -> str:
        return f"/api/v1/{self.sub}/{self.cidade}/{recurso}/{int(pagina)}/{int(limite)}"

    def caminho_estrutura(self, recurso: str) -> str:
        return f"/api/v1/{self.sub}/{self.cidade}/{recurso}/estrutura-entidade"

    def caminho_um(self, recurso: str, ident: int) -> str:
        return f"/api/v1/{self.sub}/{self.cidade}/{recurso}/{int(ident)}"

    def get(self, caminho: str, params: dict | None = None) -> Any:
        aceito = checa_operacao("GET", caminho, subdominio=self.sub, cidade=self.cidade)
        consulta = checa_query(params)
        payload = le_payload(self.config.token or "")
        self._checa_exp(payload)
        tentativas = self._estrategias(payload)
        viu_401 = False
        for i, est in enumerate(tentativas):
            try:
                headers = self._headers(payload, est)
            except FalhaCredencial:
                if i + 1 < len(tentativas):
                    continue
                raise
            r = self._envia("GET", aceito, params=consulta, headers=headers)
            if r.status_code != 401:
                self._memoria = est
                return self._corpo(r)
            viu_401 = True
            if i + 1 < len(tentativas):
                log.info("EDDYDATA GET %s -> 401; outra tentativa", caminho_modelo(aceito))
                continue
            break
        self._memoria = None
        if viu_401:
            raise FalhaCredencial("A Eddydata recusou a credencial.")
        raise FalhaCredencial("Token Eddydata sem chave para a assinatura.")

    def _checa_exp(self, payload: dict) -> None:
        exp = payload.get("exp")
        if exp is None:
            return
        try:
            exp_i = int(exp)
        except (TypeError, ValueError):
            raise FalhaCredencial("Token Eddydata com exp ilegível.") from None
        if exp_i <= int(self.relogio_epoch()):
            raise FalhaCredencial("Token Eddydata vencido. Atualize a variável de ambiente do token.")

    def _id(self, payload: dict) -> int:
        try:
            return int(payload.get("id", 0) or 0)
        except (TypeError, ValueError):
            return 0

    def _par(self, payload: dict) -> list[str]:
        modo = self.config.assinatura
        if modo == "infinity":
            return ["infinity", "nenhuma"]
        if modo == "nenhuma":
            return ["nenhuma", "infinity"]
        if self._id(payload) == 0:
            return ["infinity", "nenhuma"]
        return ["formula", "infinity"]

    def _estrategias(self, payload: dict) -> list[str]:
        par = self._par(payload)
        if self._memoria in par:
            return [self._memoria] + [e for e in par if e != self._memoria]
        return par

    def _headers(self, payload: dict, estrategia: str) -> dict[str, str]:
        agora = int(self.relogio_epoch())
        headers = {"Authorization": f"JWT {self.config.token}", "agora": str(agora)}
        if estrategia == "nenhuma":
            return headers
        chave = payload.get("chave")
        if not isinstance(chave, str) or not chave.startswith("$2"):
            raise FalhaCredencial("Token Eddydata sem chave para a assinatura.")
        if estrategia == "infinity":
            material = b"Infinity"
        else:
            try:
                iat = int(payload["iat"])
                ident = self._id(payload)
                if ident == 0:
                    raise FalhaCredencial("Token Eddydata sem chave para a assinatura.")
            except (KeyError, TypeError, ValueError):
                raise FalhaCredencial("Token Eddydata sem chave para a assinatura.") from None
            material = _fixed0((agora - iat) / ident).encode()
        try:
            codigo = bcrypt.hashpw(material, chave.encode("utf-8")).decode("ascii")
        except Exception:
            raise FalhaCredencial("Não foi possível assinar a chamada Eddydata.") from None
        headers["codigo"] = codigo
        return headers

    def _envia(self, metodo: str, caminho: str, **kw) -> httpx.Response:
        modelo = caminho_modelo(caminho)
        ultimo: Exception | None = None
        for tentativa in range(self.config.tentativas + 1):
            self._throttle.espera()
            self.chamadas += 1
            t0 = self.relogio()
            try:
                r = self._http.request(metodo, caminho, **kw)
            except httpx.TimeoutException:
                ultimo = FalhaRede("Eddydata não respondeu (timeout)")
                log.info("EDDYDATA %s %s timeout (tentativa %d)", metodo, modelo, tentativa + 1)
            except httpx.TransportError as exc:
                ultimo = FalhaRede(f"erro de conexão com a Eddydata ({type(exc).__name__})")
                log.info("EDDYDATA %s %s erro de conexão %s (tentativa %d)", metodo, modelo,
                         type(exc).__name__, tentativa + 1)
            else:
                ms = (self.relogio() - t0) * 1000
                log.info("EDDYDATA %s %s -> %d em %.0f ms (tentativa %d)", metodo, modelo, r.status_code, ms,
                         tentativa + 1)
                filtros = _filtros_config(r) if r.status_code == 500 else None
                if filtros is not None:
                    raise ErroConfiguracao(filtros)
                if r.status_code != 429 and r.status_code < 500:
                    return r
                ultimo = ErroEddydata(f"Eddydata respondeu {r.status_code}", r.status_code)
                if tentativa < self.config.tentativas:
                    self.dormir(self._espera(tentativa, r.headers.get("Retry-After")))
                continue
            if tentativa < self.config.tentativas:
                self.dormir(self._espera(tentativa, None))
        raise ultimo  # type: ignore[misc]

    def _espera(self, tentativa: int, retry_after: str | None) -> float:
        base = min(self.config.backoff_s * (2 ** tentativa), self.config.backoff_max_s)
        if retry_after:
            try:
                return min(max(float(retry_after), base), self.config.backoff_max_s)
            except ValueError:
                pass
        return base

    def _corpo(self, r: httpx.Response) -> Any:
        if r.status_code in (204, 404):
            return {"content": [], "first": True, "last": True}
        if r.status_code != 200:
            raise ErroEddydata(f"Eddydata respondeu {r.status_code}", r.status_code)
        try:
            return r.json()
        except Exception:
            raise ErroEddydata("Eddydata respondeu fora do formato de página", r.status_code) from None

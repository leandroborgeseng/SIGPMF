"""Configuração do conector Eddydata, só por variável de ambiente.

Sem EDDYDATA_BASE_URL ou sem EDDYDATA_SUBDOMINIO o conector fica desligado.
Homologação só entra com EDDYDATA_USAR_HOMOLOG=true, e nesse modo a produção
não é consultada. Não há troca automática entre as duas bases e nenhum host
padrão no código.
"""
import logging
import math
import os
from dataclasses import dataclass
from urllib.parse import urlsplit

log = logging.getLogger("sigpmf.conector.eddydata")

_MODOS = ("auto", "infinity", "nenhuma")


def _env(nome: str) -> str | None:
    v = os.environ.get(nome)
    return v.strip() if v and v.strip() else None


def _num(nome: str, padrao: float, minimo: float, maximo: float) -> float:
    v = _env(nome)
    try:
        x = float(v) if v is not None else padrao
    except ValueError:
        x = None
    if x is None or not math.isfinite(x):
        log.warning("%s inválida; usando o padrão %s.", nome, padrao)
        x = padrao
    return min(max(x, minimo), maximo)


def _url(nome: str) -> str | None:
    v = _env(nome)
    if not v:
        return None
    p = urlsplit(v)
    if p.scheme not in ("https", "http") or not p.hostname or p.username or p.password or p.query or p.fragment:
        log.warning("%s inválida; conector desligado.", nome)
        return None
    return f"{p.scheme}://{p.netloc}"


def _sub(nome: str) -> str | None:
    v = _env(nome)
    if not v:
        return None
    if len(v) > 20 or not v.replace("_", "").isalnum():
        log.warning("%s inválida; conector desligado.", nome)
        return None
    return v


def _ligado(nome: str) -> bool:
    return (_env(nome) or "").lower() == "true"


@dataclass(repr=False)
class ConfigEddydata:
    base_url: str | None
    subdominio: str | None
    token: str | None
    base_url_homolog: str | None
    subdominio_homolog: str | None
    usar_homolog: bool
    cidade: str
    timeout_s: float
    tentativas: int
    req_por_s: float
    limite_pagina: int
    assinatura: str
    exercicios_atras: int
    carregar_almox: bool
    # Aditivo: omissão continua no padrão 1 (ano seguinte). Não grava ambiente.
    exercicios_frente: int = 1
    backoff_s: float = 0.5
    backoff_max_s: float = 30.0

    def __repr__(self) -> str:
        return f"ConfigEddydata(habilitado={self.habilitado}, assinatura={self.assinatura})"

    def par_ativo(self) -> tuple[str, str, str] | None:
        """(rótulo, url, subdomínio) da única base em vigor, ou None se faltar peça."""
        if self.usar_homolog:
            url, sub, rotulo = self.base_url_homolog, self.subdominio_homolog, "homologacao"
        else:
            url, sub, rotulo = self.base_url, self.subdominio, "producao"
        if url and sub and self.token:
            return rotulo, url, sub
        return None

    @property
    def habilitado(self) -> bool:
        return self.par_ativo() is not None

    @property
    def subdominio_ativo(self) -> str | None:
        par = self.par_ativo()
        return par[2] if par else None

    @property
    def base_ativa(self) -> str | None:
        par = self.par_ativo()
        return par[1] if par else None

    def motivo_desligado(self) -> str:
        faltam = []
        if self.usar_homolog:
            if not self.base_url_homolog:
                faltam.append("EDDYDATA_BASE_URL_HOMOLOG")
            if not self.subdominio_homolog:
                faltam.append("EDDYDATA_SUBDOMINIO_HOMOLOG")
        else:
            if not self.base_url:
                faltam.append("EDDYDATA_BASE_URL")
            if not self.subdominio:
                faltam.append("EDDYDATA_SUBDOMINIO")
        if not self.token:
            faltam.append("EDDYDATA_TOKEN")
        lista = ", ".join(faltam) or "EDDYDATA_BASE_URL, EDDYDATA_SUBDOMINIO"
        return (f"Conector Eddydata desligado: defina {lista}. "
                "Não há troca automática entre produção e homologação.")

    def resumo_publico(self) -> dict:
        """Sem host, subdomínio, token ou cabeçalho. A tela e a auditoria usam isto."""
        return {
            "habilitado": self.habilitado,
            "assinatura": self.assinatura,
            "limite_pagina": self.limite_pagina,
            "req_por_s": self.req_por_s,
            "almox_na_carga": self.carregar_almox,
            "exercicios_atras": self.exercicios_atras,
            "exercicios_frente": self.exercicios_frente,
            "homologacao": self.usar_homolog,
        }

    @classmethod
    def do_ambiente(cls) -> "ConfigEddydata":
        modo = (_env("EDDYDATA_ASSINATURA") or "auto").lower()
        if modo not in _MODOS:
            log.warning("EDDYDATA_ASSINATURA inválida; usando auto.")
            modo = "auto"
        cidade = _env("EDDYDATA_CIDADE") or "1"
        if not cidade.isdigit() or len(cidade) > 6:
            log.warning("EDDYDATA_CIDADE inválida; usando 1.")
            cidade = "1"
        return cls(
            base_url=_url("EDDYDATA_BASE_URL"),
            subdominio=_sub("EDDYDATA_SUBDOMINIO"),
            token=_env("EDDYDATA_TOKEN"),
            base_url_homolog=_url("EDDYDATA_BASE_URL_HOMOLOG"),
            subdominio_homolog=_sub("EDDYDATA_SUBDOMINIO_HOMOLOG"),
            usar_homolog=_ligado("EDDYDATA_USAR_HOMOLOG"),
            cidade=cidade,
            timeout_s=_num("EDDYDATA_TIMEOUT_S", 30, 1, 120),
            tentativas=int(_num("EDDYDATA_TENTATIVAS", 3, 0, 8)),
            req_por_s=_num("EDDYDATA_REQ_POR_S", 2, 0.1, 20),
            limite_pagina=int(_num("EDDYDATA_LIMITE_PAGINA", 200, 1, 1000)),
            assinatura=modo,
            exercicios_atras=int(_num("EDDYDATA_EXERCICIOS_ATRAS", 1, 0, 10)),
            exercicios_frente=int(_num("EDDYDATA_EXERCICIOS_FRENTE", 1, 0, 10)),
            carregar_almox=_ligado("EDDYDATA_CARREGAR_ALMOX"),
        )

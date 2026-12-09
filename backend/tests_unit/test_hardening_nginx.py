"""Endurecimento do proxy (04/12/2026): esquema original repassado ao backend, redes confiáveis restritas, HSTS e CSP.

Testes estáticos sobre frontend/nginx.conf, frontend/security-*.conf, frontend/Dockerfile e docker-compose.yml:
rodam sem banco e sem nginx. Sem as mudanças, ficam vermelhos (o nginx fixava `X-Forwarded-Proto $scheme`, o compose
não definia FORWARDED_ALLOW_IPS e não havia HSTS nem CSP)."""
import ipaddress
import re
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parents[2]
FRONT = RAIZ / "frontend"


def _ler(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _sem_comentarios(txt: str) -> str:
    return "\n".join(ln.split("#", 1)[0] if not ln.lstrip().startswith("add_header") else ln for ln in txt.splitlines())


def _forwarded_allow_ips() -> list[str]:
    compose = yaml.safe_load(_ler(RAIZ / "docker-compose.yml"))
    bruto = str(compose["services"]["backend"]["environment"]["FORWARDED_ALLOW_IPS"])
    m = re.fullmatch(r"\$\{FORWARDED_ALLOW_IPS:-([^}]*)\}", bruto)
    valor = m.group(1) if m else bruto
    return [x.strip() for x in valor.split(",") if x.strip()]


def test_compose_confia_so_em_redes_privadas():
    redes = _forwarded_allow_ips()
    assert redes, "FORWARDED_ALLOW_IPS vazio"
    assert "*" not in redes
    for r in redes:
        rede = ipaddress.ip_network(r, strict=False)
        assert rede.is_private or rede.is_loopback, f"{r} não é rede privada/loopback"
        assert not rede.is_global


def test_nginx_repassa_proto_original_com_fallback_para_scheme():
    conf = _sem_comentarios(_ler(FRONT / "nginx.conf"))
    assert not re.search(r"proxy_set_header\s+X-Forwarded-Proto\s+\$scheme\s*;", conf)
    linhas = re.findall(r"proxy_set_header\s+X-Forwarded-Proto\s+(\S+)\s*;", conf)
    assert len(linhas) == 2 and set(linhas) == {"$sigpmf_proto"}  # /api/ e o upload da SIL
    mapa = re.search(r"map\s+\$http_x_forwarded_proto\s+\$sigpmf_proto\s*\{(.*?)\}", conf, re.S)
    assert mapa, "falta o map do X-Forwarded-Proto"
    corpo = mapa.group(1)
    assert re.search(r"default\s+\$scheme\s*;", corpo)
    assert re.search(r"https\s+https\s*;", corpo) and re.search(r"\bhttp\s+http\s*;", corpo)


def test_hsts_so_em_https_sem_subdominios():
    conf = _sem_comentarios(_ler(FRONT / "nginx.conf"))
    mapa = re.search(r"map\s+\$sigpmf_proto\s+\$sigpmf_hsts\s*\{(.*?)\}", conf, re.S)
    assert mapa, "falta o map do HSTS"
    m = re.search(r'https\s+"max-age=(\d+)"\s*;', mapa.group(1))
    assert m and int(m.group(1)) == 86400  # rampa de 1 dia; subir para 31536000 depois
    assert "includeSubDomains" not in mapa.group(1) and "preload" not in mapa.group(1)
    assert re.search(r'default\s+""\s*;', mapa.group(1))
    basicos = _ler(FRONT / "security-headers.conf")
    assert re.search(r"add_header\s+Strict-Transport-Security\s+\$sigpmf_hsts\s+always\s*;", basicos)
    for nome in ("X-Content-Type-Options", "X-Frame-Options", "Referrer-Policy"):
        assert nome in basicos


def _csp() -> dict[str, list[str]]:
    txt = _ler(FRONT / "security-csp.conf")
    m = re.search(r'add_header\s+(Content-Security-Policy(?:-Report-Only)?)\s+"([^"]+)"\s+always\s*;', txt)
    assert m, "falta o cabeçalho de CSP"
    dirs: dict[str, list[str]] = {}
    for parte in m.group(2).split(";"):
        itens = parte.split()
        if itens:
            dirs[itens[0]] = itens[1:]
    return dirs


def test_csp_compativel_com_o_spa_e_sem_origem_externa():
    d = _csp()
    assert d["default-src"] == ["'self'"]
    assert d["script-src"] == ["'self'"]  # sem unsafe-inline nem unsafe-eval
    assert d["object-src"] == ["'none'"] and d["frame-ancestors"] == ["'none'"]
    assert d["base-uri"] == ["'self'"] and d["form-action"] == ["'self'"]
    assert d["connect-src"] == ["'self'"]  # chamadas à API do mesmo domínio
    assert "'unsafe-inline'" in d["style-src"]  # React usa style="" (checado no build: sem script inline)
    assert set(d["img-src"]) == {"'self'", "data:"} and set(d["font-src"]) == {"'self'", "data:"}
    for itens in d.values():
        assert not any(x == "*" or x.startswith(("http:", "https:")) for x in itens)


def test_nginx_inclui_csp_so_nas_paginas_do_spa():
    conf = _ler(FRONT / "nginx.conf")
    blocos = dict(re.findall(r"location\s+(=\s+\S+|/\S*)\s*\{(.*?)\n  \}", conf, re.S))
    assert "include /etc/nginx/sigpmf-csp.conf;" in blocos["/"]
    assert "include /etc/nginx/sigpmf-csp.conf;" in blocos["/assets/"]
    for loc in ("/", "/assets/"):  # add_header do location apaga os do server: tem que repetir os básicos
        assert "include /etc/nginx/sigpmf-headers.conf;" in blocos[loc]
    assert "sigpmf-csp" not in blocos["/api/"]
    assert re.search(r"^\s*include /etc/nginx/sigpmf-headers\.conf;", conf, re.M)
    dockerfile = _ler(FRONT / "Dockerfile")
    assert "security-headers.conf /etc/nginx/sigpmf-headers.conf" in dockerfile
    assert "security-csp.conf /etc/nginx/sigpmf-csp.conf" in dockerfile

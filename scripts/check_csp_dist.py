#!/usr/bin/env python3
"""Confere o build do SPA (frontend/dist) contra a CSP de frontend/security-csp.conf, sem navegador.

Falha se o build tiver script inline, handler inline (onclick=...), eval/new Function, ou carregar recurso de origem
externa (script, css, imagem, fonte, fetch/XHR com URL absoluta http/https fora do próprio domínio). Uso:
  python3 scripts/check_csp_dist.py frontend/dist
A conferência no navegador (Chrome headless, 25 rotas, 0 violações) está em docs/OPERATIONS.md."""
import re
import sys
from pathlib import Path

raiz = Path(__file__).resolve().parents[1]
dist = Path(sys.argv[1] if len(sys.argv) > 1 else raiz / "frontend" / "dist")
erros: list[str] = []

html = (dist / "index.html").read_text(encoding="utf-8")
for m in re.finditer(r"<script\b([^>]*)>", html, re.I):
    if "src=" not in m.group(1):
        erros.append("index.html tem <script> inline")
if re.search(r"\son[a-z]+\s*=", html, re.I):
    erros.append("index.html tem handler inline (on*=)")
for url in re.findall(r'(?:src|href)="(https?://[^"]+)"', html):
    erros.append(f"index.html referencia origem externa: {url}")

# URLs absolutas usadas como recurso no JS/CSS (namespaces XML e links de texto são ignorados)
IGNORA = ("http://www.w3.org/", "https://www.w3.org/", "https://react.dev", "https://reactjs.org", "http://localhost",
          "https://github.com/", "https://developer.mozilla.org", "https://legacy.reactjs.org")
for arq in sorted(dist.rglob("*")):
    if arq.suffix not in (".js", ".css"):
        continue
    txt = arq.read_text(encoding="utf-8", errors="replace")
    if arq.suffix == ".js":
        if re.search(r"\beval\s*\(", txt):
            erros.append(f"{arq.name}: usa eval(")
        if re.search(r"new\s+Function\s*\(", txt):
            erros.append(f"{arq.name}: usa new Function(")
    for u in set(re.findall(r"""(?:fetch\(|\.open\(["'][A-Z]+["'],|@import\s+(?:url\()?|url\()\s*["']?(https?://[^"')\s]+)""", txt)):
        if not u.startswith(IGNORA):
            erros.append(f"{arq.name}: recurso externo {u}")

if erros:
    print("CSP incompatível com o build:", *sorted(set(erros)), sep="\n - ")
    sys.exit(1)
print("build compatível com a CSP: sem script inline, eval nem recurso externo")

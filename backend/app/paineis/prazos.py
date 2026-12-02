"""Prazos do painel de secretaria.

Só entra o que já tem data no plano de governo (projetos e marcos). Sem data não vira prazo:
a tela mostra "sem fonte" em vez de inventar processo, unidade ou dia.

Quem pode ver qual secretaria continua sendo `escopo_do_usuario` na rota. Aqui só se monta a lista.
"""
from app.paineis.privacidade import valor_protegido

TEXTO_PRIVACIDADE = "Oculto por privacidade"


def nome_na_folha(codigo: str | None) -> str | None:
    """Nome padronizado da folha (o mesmo mapa do RH) para travar o filtro. Código desconhecido não ganha nome novo."""
    if not codigo:
        return None
    from app.silver.rh import SECRETARIAS
    alvo = codigo.upper()
    for trecho, nome in SECRETARIAS:
        if trecho == alvo:
            return nome
    return None


def _data(valor) -> str | None:
    s = str(valor or "").strip()
    if len(s) < 10 or s[4] != "-" or s[7] != "-":
        return None
    ano, mes, dia = s[:4], s[5:7], s[8:10]
    if not (ano + mes + dia).isdigit():
        return None
    return f"{ano}-{mes}-{dia}"


def _n(valor) -> int | None:
    if isinstance(valor, bool) or not isinstance(valor, int):
        return None
    return valor


def _item(ident: str, titulo: str, unidade: str | None, prazo: str, concluido: bool, n: int | None, k: int) -> dict:
    sup = n is not None and valor_protegido(n, k)
    return {"id": ident, "titulo": TEXTO_PRIVACIDADE if sup else titulo[:200], "unidade": None if sup else unidade,
            "prazo": prazo, "concluido": concluido, "n": n, "suprimido": sup}


def montar_prazos(estado: dict | None, secretaria: str | None, k: int) -> dict:
    """Itens com data real, ordenados pelo prazo. Sem nenhum prazo datado: estado sem_fonte e lista vazia."""
    itens: list[dict] = []
    for p in (estado or {}).get("projects") or []:
        if not isinstance(p, dict) or p.get("archived"):
            continue
        dep = str(p.get("departmentId") or "")
        if secretaria and dep != secretaria:
            continue
        titulo = str(p.get("title") or "Prazo")
        unidade = str(p.get("unidade") or p.get("unit") or "").strip()[:120] or None
        due = _data(p.get("due"))
        if due:
            itens.append(_item(f"p-{p.get('id')}", titulo, unidade, due, p.get("done") is True, _n(p.get("n")), k))
        for i, m in enumerate(p.get("milestones") or []):
            if not isinstance(m, dict):
                continue
            md = _data(m.get("due"))
            if not md:
                continue
            itens.append(_item(f"p-{p.get('id')}-m-{i}", str(m.get("title") or titulo), unidade, md,
                               m.get("done") is True, _n(m.get("n")), k))
    if not itens:
        return {"estado": "sem_fonte", "itens": []}
    itens.sort(key=lambda i: (i["prazo"] or "9999-99-99", str(i["id"])))
    return {"estado": "ok", "itens": itens}

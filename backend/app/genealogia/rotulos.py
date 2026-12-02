"""Parentesco pelo caminho inteiro, da pessoa central até o card.

A aresta só diz a relação entre as duas pontas dela. Avó, irmão e o outro
genitor de um filho são a composição dos saltos. O sexo do cadastro escolhe
a forma: código 1 = masculino, 2 = feminino. M e F já gravados no ouro também
valem. Sem sexo conhecido, a forma é neutra.
"""
from __future__ import annotations

_MASCULINO = frozenset({"1", "M", "MASCULINO", "MASC"})
_FEMININO = frozenset({"2", "F", "FEMININO", "FEM"})

# Nó com este tanto de filhos ou mais é suspeito de homônimo. A árvore exibe no máximo este tanto.
LIMITE_FILHOS_HOMONIMO = 50


def sexo_codigo(valor) -> str | None:
    """'M', 'F' ou None. Não devolve o texto cru do cadastro."""
    if valor is None or isinstance(valor, bool):
        return None
    texto = str(valor).strip().upper()
    if texto in _MASCULINO:
        return "M"
    if texto in _FEMININO:
        return "F"
    return None


def _sem_acento(texto: str) -> str:
    trocas = str.maketrans("áàâãäéèêëíìîïóòôõöúùûüç", "aaaaaeeeeiiiiooooouuuuc")
    return texto.translate(trocas)


def classe_parentesco(parentesco: str | None) -> str:
    """genitor, filho, conjuge ou outro, a partir da palavra da aresta."""
    bruto = _sem_acento((parentesco or "").strip().lower())
    if not bruto:
        return "outro"
    if "conjug" in bruto or bruto in {"esposo", "esposa", "ex"}:
        return "conjuge"
    tem_mae = "mae" in bruto or bruto.startswith("genitor")
    tem_pai = "pai" in bruto
    if tem_mae or tem_pai:
        return "genitor"
    if bruto.startswith("filho") or bruto.startswith("filha") or bruto in {"descendente", "neto", "neta", "neto(a)"}:
        return "filho"
    return "outro"


def classe_local(conhecido: str, origem: str, destino: str, sentido: str, parentesco: str | None) -> str:
    """Classe da outra ponta em relação a `conhecido` (um salto só)."""
    sentido_n = (sentido or "").strip().lower()
    if sentido_n == "conjuge":
        return "conjuge"
    if conhecido == origem:
        if sentido_n == "descendente":
            return "filho"
        if sentido_n == "ascendente":
            return "genitor"
    elif conhecido == destino:
        if sentido_n == "ascendente":
            return "filho"
        if sentido_n == "descendente":
            return "genitor"
    return classe_parentesco(parentesco)


def compor(tipo_anterior: str, classe_nova: str) -> str:
    """Papel da pessoa nova em relação à central, dado o papel de quem está no meio."""
    if tipo_anterior == "ego":
        return {"genitor": "genitor", "filho": "filho", "conjuge": "conjuge"}.get(classe_nova, "outro")
    return {
        ("genitor", "genitor"): "avo",
        ("genitor", "filho"): "irmao",
        ("filho", "filho"): "neto",
        ("filho", "genitor"): "conjuge",
    }.get((tipo_anterior, classe_nova), "outro")


def classe_mae_ou_pai(parentesco: str | None) -> str | None:
    """'mae' ou 'pai' quando a aresta distingue. 'mãe/pai' fica de fora."""
    bruto = _sem_acento((parentesco or "").strip().lower())
    tem_mae = "mae" in bruto
    tem_pai = "pai" in bruto
    if tem_mae == tem_pai:
        return None
    return "mae" if tem_mae else "pai"


def genitores_fracos(candidatos: list[tuple[str, str, float]]) -> dict[str, str]:
    """Pessoas que não são o genitor de maior confiança.

    `candidatos` é (pessoa, 'mae'|'pai', confiança). A de maior nota permanece.
    Empate de nota: fica a chave menor, para o resultado não mudar de leitura em leitura.
    """
    melhor: dict[str, dict[str, float]] = {"mae": {}, "pai": {}}
    for pessoa, classe, nota in candidatos:
        if classe not in melhor:
            continue
        atual = melhor[classe].get(pessoa)
        if atual is None or nota > atual:
            melhor[classe][pessoa] = nota
    fracos: dict[str, str] = {}
    rotulo_fraco = {"mae": "possível mãe", "pai": "possível pai"}
    for classe, notas in melhor.items():
        if len(notas) < 2:
            continue
        ordenado = sorted(notas.items(), key=lambda item: (-item[1], item[0]))
        for pessoa, _nota in ordenado[1:]:
            fracos[pessoa] = rotulo_fraco[classe]
    return fracos


def lado_linha(sexo: str | None, parentesco: str | None) -> str | None:
    """paterno ou materno, pelo sexo do genitor intermediário ou pela palavra da aresta."""
    if sexo == "M":
        return "paterno"
    if sexo == "F":
        return "materno"
    bruto = _sem_acento((parentesco or "").strip().lower())
    tem_mae = "mae" in bruto
    tem_pai = "pai" in bruto
    if tem_mae == tem_pai:
        return None
    return "paterno" if tem_pai else "materno"


def rotulo(tipo: str, sexo: str | None, *, lado: str | None = None, via: str | None = None) -> str:
    """Forma exibida no card. Sexo None usa a forma neutra."""
    if tipo == "genitor":
        return {"M": "pai", "F": "mãe"}.get(sexo or "", "genitor")
    if tipo == "avo":
        if lado == "paterno":
            return {"M": "avô paterno", "F": "avó paterna"}.get(sexo or "", "avô/avó paterno(a)")
        if lado == "materno":
            return {"M": "avô materno", "F": "avó materna"}.get(sexo or "", "avô/avó materno(a)")
        return {"M": "avô", "F": "avó"}.get(sexo or "", "avô/avó")
    if tipo == "filho":
        return {"M": "filho", "F": "filha"}.get(sexo or "", "filho ou filha")
    if tipo == "neto":
        return {"M": "neto", "F": "neta"}.get(sexo or "", "neto ou neta")
    if tipo == "irmao":
        return {"M": "irmão", "F": "irmã"}.get(sexo or "", "irmão ou irmã")
    if tipo == "conjuge":
        return "cônjuge ou ex"
    nome = (via or "").strip()
    if nome and nome != "Nome não informado":
        return f"parente (via {nome})"
    return "parente"


def _classe_e_palavra(conhecido: str, hops) -> tuple[str, str]:
    for aresta in hops or []:
        origem = getattr(aresta, "de", None)
        if origem is None:
            origem = getattr(aresta, "origem", None)
        destino = getattr(aresta, "para", None)
        if destino is None:
            destino = getattr(aresta, "destino", None)
        sentido = getattr(aresta, "sentido", "") or ""
        parentesco = getattr(aresta, "parentesco", "") or ""
        if conhecido in (origem, destino):
            return classe_local(conhecido, origem, destino, sentido, parentesco), parentesco
    if hops:
        parentesco = getattr(hops[0], "parentesco", "") or ""
        return classe_parentesco(parentesco), parentesco
    return "outro", ""


def atribuir_relacoes(foco: str, ascendentes, descendentes, laterais, sexos: dict[str, str | None],
                      nomes: dict[str, str | None]) -> dict[str, str]:
    """Um rótulo por chave, na ordem nível 1 → nível 2, depois os colaterais."""
    tipo = {foco: "ego"}
    lado: dict[str, str | None] = {}
    saida: dict[str, str] = {}
    grupos = sorted(ascendentes, key=lambda item: item[0])
    grupos += sorted(descendentes, key=lambda item: item[0])
    grupos += list(laterais)
    for _nivel, chave, via, hops in grupos:
        base = via or foco
        classe, palavra = _classe_e_palavra(base, hops)
        novo = compor(tipo.get(base, "outro"), classe)
        tipo[chave] = novo
        if novo == "genitor":
            lado[chave] = lado_linha(sexos.get(chave), palavra)
        lado_card = lado.get(base) if novo == "avo" else None
        via_nome = nomes.get(base) if base != foco else None
        saida[chave] = rotulo(novo, sexos.get(chave), lado=lado_card, via=via_nome)
    return saida

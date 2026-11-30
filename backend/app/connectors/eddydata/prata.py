"""Projeção da resposta Eddydata para a bronze. Sem rede e sem pessoa.

Unidade fica só com id, código, nome, tipo e ativo. Favorecido pessoa física
guarda o CPF mascarado. Nenhum campo de saúde ou folha é copiado.
"""
import re
from datetime import date

from app.connectors.eddydata.recursos import COLUNAS_ESPERADAS

_PII_IGUAL = {"telefone", "email", "responsavel", "fone", "celular"}


def _compacta(chave: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(chave).casefold())


def chave_pii(chave: str) -> bool:
    n = _compacta(chave)
    return "cpf" in n or n in _PII_IGUAL


def mascara_cpf(digitos: str) -> str:
    """***.456.789-** a partir de 11 dígitos. Outro tamanho volta vazio."""
    if len(digitos) != 11 or not digitos.isdigit():
        return ""
    return f"***.{digitos[3:6]}.{digitos[6:9]}-**"


def _digitos(valor) -> str:
    return re.sub(r"\D", "", "" if valor is None else str(valor))


def _inteiro(valor) -> int | None:
    if isinstance(valor, bool) or valor is None:
        return None
    if isinstance(valor, int):
        return valor
    if isinstance(valor, str) and valor.strip().isdigit():
        return int(valor.strip())
    return None


def _texto(valor, limite: int = 300) -> str | None:
    if valor is None or isinstance(valor, (dict, list, bool)):
        return None
    s = str(valor).strip()
    return (s[:limite] or None) if s else None


def _numero(valor) -> str | None:
    if valor is None or isinstance(valor, (dict, list, bool)):
        return None
    s = str(valor).strip().replace(",", ".")
    if not re.fullmatch(r"-?\d+(\.\d+)?", s):
        return None
    return s


def _data(valor) -> str | None:
    if not isinstance(valor, str):
        return None
    m = re.match(r"(\d{4}-\d{2}-\d{2})", valor.strip())
    return m.group(1) if m else None


def _ano_de(valor) -> int | None:
    n = _inteiro(valor)
    if n is not None and 1900 <= n <= 2200:
        return n
    if isinstance(valor, str):
        m = re.match(r"(\d{4})", valor.strip())
        if m and 1900 <= int(m.group(1)) <= 2200:
            return int(m.group(1))
    return None


def _primeiro(item: dict, *chaves: str):
    for k in chaves:
        if k in item and item[k] not in (None, ""):
            return item[k]
    return None


def _id_aninhado(item: dict, *chaves: str) -> str | None:
    for k in chaves:
        v = item.get(k)
        if isinstance(v, dict):
            i = _inteiro(v.get("id"))
            if i is not None:
                return str(i)
        else:
            i = _inteiro(v)
            if i is not None:
                return str(i)
    return None


def _id(item: dict) -> str | None:
    i = _inteiro(item.get("id"))
    return str(i) if i is not None else None


def _ano_item(item: dict, data: str | None) -> int | None:
    achado = _ano_de(_primeiro(item, "ano", "anoExercicio"))
    if achado is not None:
        return achado
    ex = item.get("exercicio")
    if isinstance(ex, dict):
        achado = _ano_de(_primeiro(ex, "ano", "anoExercicio"))
        if achado is not None:
            return achado
    return int(data[:4]) if data else None


def _favorecido(item: dict) -> dict:
    doc = _digitos(_primeiro(item, "documento", "cpfCnpj", "cnpjCpf", "cnpj", "cpf"))
    if len(doc) == 11:
        tipo, documento = "PF", mascara_cpf(doc)
    elif len(doc) == 14:
        tipo, documento = "PJ", doc
    else:
        tipo, documento = None, None
    nome = _texto(_primeiro(item, "nome", "razao", "razaoSocial", "nomeRazao"), 200)
    return {"id": _id(item), "nome": nome, "documento": documento, "tipo": tipo}


def projeta(recurso: str, item) -> dict | None:
    """Uma linha segura para a bronze, ou None se não houver id."""
    if not isinstance(item, dict):
        return None
    ident = _id(item)
    if ident is None:
        return None
    if recurso == "unidades":
        return {
            "id": ident,
            "codigo": _texto(_primeiro(item, "codigo", "codigoUnidade"), 40),
            "nome": _texto(_primeiro(item, "nome", "descricao"), 200),
            "tipo": _texto(item.get("tipo"), 20),
            "ativo": item.get("ativo") if isinstance(item.get("ativo"), bool) else None,
        }
    if recurso == "favorecidos":
        linha = _favorecido(item)
        linha["id"] = ident
        return linha
    data = _data(_primeiro(item, "data", "dataEmpenho", "dataLiquidacao", "dataPagamento", "dataInicio", "dataEmissao"))
    inicio = _data(_primeiro(item, "vigenciaInicio", "dataInicio", "inicio"))
    fim = _data(_primeiro(item, "vigenciaFim", "dataFim", "fim"))
    valor = _numero(_primeiro(item, "valor", "valorEmpenho", "valorLiquidado", "valorPago", "dotacao", "valorOrcado"))
    ano = _ano_item(item, data or inicio)
    base = {
        "id": ident,
        "codigo": _texto(_primeiro(item, "codigo", "codigoUnidade"), 80),
        "nome": _texto(_primeiro(item, "nome", "descricao"), 200),
        "descricao": _texto(_primeiro(item, "descricao", "nome"), 300),
        "numero": _texto(_primeiro(item, "numero", "nr", "numeroEmpenho"), 80),
        "tipo": _texto(item.get("tipo"), 20),
        "objeto": _texto(_primeiro(item, "objeto", "descricao"), 500),
        "valor": valor,
        "data": data,
        "ano": ano,
        "vigencia_inicio": inicio,
        "vigencia_fim": fim,
        "ativo": item.get("ativo") if isinstance(item.get("ativo"), bool) else None,
        "aditivos": _inteiro(_primeiro(item, "aditivos", "quantidadeAditivos")),
        "fiscal": _texto(_primeiro(item, "fiscal", "nomeFiscal"), 200),
        "autor": _texto(_primeiro(item, "autor", "parlamentar"), 200),
        "quantidade": _numero(item.get("quantidade")),
        "unidade_id": _id_aninhado(item, "unidade", "unidadeId"),
        "departamento_id": _id_aninhado(item, "departamento", "departamentoId"),
        "programa_id": _id_aninhado(item, "programa", "programaId"),
        "ficha_id": _id_aninhado(item, "ficha", "fichaDespesa", "fichaId"),
        "favorecido_id": _id_aninhado(item, "favorecido", "favorecidoId"),
        "orgao_id": _id_aninhado(item, "orgao", "orgaoId"),
        "exercicio_id": _id_aninhado(item, "exercicio", "exercicioId"),
        "empenho_id": _id_aninhado(item, "empenho", "empenhoId"),
        "liquidacao_id": _id_aninhado(item, "liquidacao", "liquidacaoId"),
        "contrato_id": _id_aninhado(item, "contrato", "contratoId"),
        "posicao_id": _id_aninhado(item, "posicao", "posicaoEstoque", "posicaoId"),
    }
    from app.connectors.eddydata.recursos import COLUNAS_BRONZE
    cols = COLUNAS_BRONZE.get(recurso)
    if not cols:
        return {"id": ident}
    return {c: base.get(c) for c in cols}


class Achados:
    def __init__(self) -> None:
        self.ppas: set[int] = set()
        self.orgaos: set[int] = set()
        self.exercicios: dict[int, int | None] = {}


_PPA = {"ppa", "ppas", "planos-plurianuais", "planosplurianuais"}
_ORG = {"orgao", "orgaos"}
_EX = {"exercicio", "exercicios"}


def absorve(achados: Achados, recurso: str, itens: list) -> None:
    """Junta ids de PPA, órgão e exercício achados numa página. Ignora PII."""
    for item in itens:
        if not isinstance(item, dict):
            continue
        if recurso == "planos-plurianuais":
            i = _inteiro(item.get("id"))
            if i is not None:
                achados.ppas.add(i)
        _anda(achados, item, recurso)


def _anda(achados: Achados, no, pai: str) -> None:
    if isinstance(no, list):
        for x in no:
            _anda(achados, x, pai)
        return
    if not isinstance(no, dict):
        return
    ident = _inteiro(no.get("id"))
    chave = pai.casefold()
    if ident is not None:
        if chave in _PPA or "anoinicial" in {_compacta(k) for k in no}:
            achados.ppas.add(ident)
        elif chave in _ORG:
            achados.orgaos.add(ident)
        elif chave in _EX:
            ano = _ano_de(_primeiro(no, "ano", "anoExercicio"))
            prev = achados.exercicios.get(ident)
            achados.exercicios[ident] = ano if ano is not None else prev
    for k, v in no.items():
        if chave_pii(k):
            continue
        _anda(achados, v, str(k))


def exercicios_no_intervalo(mapa: dict[int, int | None], hoje: date, atras: int) -> list[int]:
    """Ano corrente e os anteriores pedidos. Sem ano conhecido, devolve os ids como vieram."""
    lo, hi = hoje.year - max(0, atras), hoje.year
    com_ano = [(i, a) for i, a in mapa.items() if a is not None]
    if com_ano:
        return sorted(i for i, a in com_ano if lo <= a <= hi)
    return sorted(mapa)


def nomes_colunas(estrutura) -> list[str] | None:
    if not isinstance(estrutura, dict) or not isinstance(estrutura.get("colunas"), list):
        return None
    nomes = []
    for c in estrutura["colunas"]:
        if not isinstance(c, dict) or not isinstance(c.get("nome"), str) or not c["nome"]:
            return None
        nomes.append(c["nome"])
    return nomes


def avisos_esquema(recurso: str, estrutura) -> list[str]:
    """Colunas esperadas que sumiram. ['formato'] quando o corpo não é o contrato."""
    nomes = nomes_colunas(estrutura)
    if nomes is None:
        return ["formato"]
    return [c for c in COLUNAS_ESPERADAS.get(recurso, ()) if c not in nomes]


def interpreta_pagina(corpo, limite: int) -> tuple[list, bool, bool | None]:
    """(itens, acabou, first). Lista pura acaba vazia ou curta. Envelope acaba em last ou content vazio."""
    if isinstance(corpo, list):
        return corpo, (len(corpo) == 0 or len(corpo) < limite), None
    if isinstance(corpo, dict) and isinstance(corpo.get("content"), list):
        content = corpo["content"]
        first = corpo.get("first") if isinstance(corpo.get("first"), bool) else None
        acabou = corpo.get("last") is True or len(content) == 0
        return content, acabou, first
    raise ValueError("pagina")

"""Projeção da resposta Eddydata para a bronze. Sem rede e sem pessoa.

Unidade fica só com id, código, nome, tipo e ativo. Favorecido pessoa física
guarda o CPF mascarado. Nenhum campo de saúde ou folha é copiado.

Os nomes de campo são os da estrutura-entidade de produção: valor_empenho,
data_empenho, valor_contrato, data_inicio, data_termino, fornecedor_id.
"""
import re
from datetime import date
from decimal import Decimal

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


def _id_plano(item: dict, chave: str) -> str | None:
    """Id de campo plano. Relação aninhada não conta: contrato não tem fornecedor."""
    v = item.get(chave)
    if isinstance(v, (dict, list, bool)) or v is None:
        return None
    i = _inteiro(v)
    return str(i) if i is not None else None


def _favorecido(item: dict) -> dict:
    doc = _digitos(_primeiro(item, "cpf_cnpj", "documento", "cpfCnpj", "cnpjCpf", "cnpj", "cpf"))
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
    data = _data(_primeiro(
        item, "data_empenho", "data_reserva", "data_estorno", "data_cadastro", "data",
        "dataEmpenho", "dataLiquidacao", "dataPagamento", "dataInicio", "dataEmissao",
    ))
    inicio = _data(_primeiro(item, "data_inicio", "vigenciaInicio", "dataInicio", "inicio"))
    fim = _data(_primeiro(item, "data_termino", "data_fim", "vigenciaFim", "dataFim", "fim"))
    valor = _numero(_primeiro(
        item, "valor_empenho", "valor_contrato", "valor_orcado", "valor",
        "valorEmpenho", "valorLiquidado", "valorPago", "dotacao", "valorOrcado",
    ))
    ano = _ano_item(item, data or inicio)
    fornecedor = _id_plano(item, "fornecedor_id")
    favorecido = _id_aninhado(item, "favorecido", "favorecido_id", "favorecidoId")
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
        "processo": _texto(item.get("processo"), 80),
        "historico": _texto(item.get("historico"), 500),
        "tipo_empenho": _texto(item.get("tipo_empenho"), 20),
        "tipo_reserva": _texto(item.get("tipo_reserva"), 20),
        "ficha_id": _id_aninhado(item, "ficha", "ficha_id", "fichaDespesa", "fichaId"),
        "favorecido_id": fornecedor if recurso == "contratos" else (favorecido or fornecedor),
        "fornecedor_id": fornecedor,
        "orgao_id": _id_aninhado(item, "orgao", "orgao_id", "orgaoId"),
        "exercicio_id": _id_aninhado(item, "exercicio", "exercicio_id", "exercicioId"),
        "empenho_id": _id_aninhado(item, "empenho", "empenhoId"),
        "liquidacao_id": _id_aninhado(item, "liquidacao", "liquidacaoId"),
        "contrato_id": _id_aninhado(item, "contrato", "contrato_id", "contratoId"),
        "licitacao_id": _id_aninhado(item, "licitacao", "licitacao_id"),
        "reserva_id": _id_aninhado(item, "reserva", "reserva_id"),
        "reserva_item_id": _id_aninhado(item, "reserva_item", "reserva_item_id"),
        "posicao_id": _id_aninhado(item, "posicao", "posicaoEstoque", "posicaoId"),
        "valor_reservado": _numero(item.get("valor_reservado")),
        "valor_estorno": _numero(item.get("valor_estorno")),
        "data_reserva": _data(item.get("data_reserva") if isinstance(item.get("data_reserva"), str) else None),
        "data_estorno": _data(item.get("data_estorno") if isinstance(item.get("data_estorno"), str) else None),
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


def id_do_ano(mapa: dict[int, int | None], ano: int) -> int | None:
    """Id que a API anunciou para o ano. Não devolve o ano, ano % 100 nem ano - 2000."""
    achados = sorted(i for i, rotulo in mapa.items() if rotulo == ano)
    return achados[0] if achados else None


def exercicios_no_intervalo(mapa: dict[int, int | None], hoje: date, atras: int,
                            frente: int = 1) -> list[int]:
    """Ids cujo ano cai entre o ano atual menos `atras` e mais `frente`.

    O id não é calculado a partir do ano. Depois de 2023 o id deixa de
    acompanhar o ano (2026=97, 2027=102). Sem ano conhecido, devolve os ids
    como a API mandou, sem inventar. O padrão é um ano para trás e um para frente.
    """
    lo = hoje.year - max(0, int(atras))
    hi = hoje.year + max(0, int(frente))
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


def estado_pagina(corpo, pagina: int, limite: int) -> tuple[list, bool]:
    """(itens, acabou). `numberOfElements` é o total geral e não decide a parada.

    Envelope: acaba com content vazio, `last` true, ou quando `pagina >= totalPages`.
    Página mais curta que o limite, no meio, não acaba. Lista pura acaba vazia ou curta.
    """
    if isinstance(corpo, list):
        return list(corpo), (len(corpo) == 0 or len(corpo) < limite)
    if isinstance(corpo, dict) and isinstance(corpo.get("content"), list):
        content = corpo["content"]
        if len(content) == 0:
            return content, True
        total = corpo.get("totalPages")
        no_fim = isinstance(total, int) and not isinstance(total, bool) and pagina >= total
        return content, corpo.get("last") is True or no_fim
    raise ValueError("pagina")


def _quantia(valor) -> Decimal:
    if isinstance(valor, Decimal):
        return valor
    if valor is None or valor == "":
        return Decimal(0)
    return Decimal(str(valor))


def empenho_liquido(linhas) -> str:
    """Anulação chega como empenho negativo, no mesmo número. O líquido é a soma."""
    def valor(linha):
        if isinstance(linha, dict):
            return linha.get("valor")
        return getattr(linha, "valor", None)

    total = sum((_quantia(valor(linha)) for linha in linhas), Decimal(0))
    return format(total.quantize(Decimal("0.01")), "f")


def reserva_liquida(itens, estornos) -> str:
    """Reserva líquida = soma dos itens − soma dos estornos."""
    def pega(row, chave):
        if isinstance(row, dict):
            return row.get(chave)
        return getattr(row, chave, None)
    reservado = sum((_quantia(pega(i, "valor_reservado")) for i in itens), Decimal(0))
    estornado = sum((_quantia(pega(e, "valor_estorno")) for e in estornos), Decimal(0))
    return format((reservado - estornado).quantize(Decimal("0.01")), "f")


def vincula_reserva(reserva: dict, contratos: list[dict]) -> list[dict]:
    """A reserva não tem contrato_id nem favorecido. Liga por licitação ou pelo processo.

    O processo do contrato vem com barra (`99001/2026`) e o da reserva sem (`990012026`).
    A comparação usa só os dígitos. Fornecedor igual não liga.
    """
    lic = "" if reserva.get("licitacao_id") in (None, "") else str(reserva.get("licitacao_id"))
    proc = _digitos(reserva.get("processo"))
    saida = []
    for contrato in contratos:
        mesmo_lic = bool(lic) and str(contrato.get("licitacao_id") or "") == lic
        outro = _digitos(contrato.get("processo"))
        mesmo_proc = bool(proc) and proc == outro
        if mesmo_lic or mesmo_proc:
            saida.append(contrato)
    return saida

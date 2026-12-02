"""Rótulo de exibição do campo sexo.

O valor gravado continua sendo o código. Esta função só traduz na leitura
(ficha, portal e visualizar como). 1 e 2 aceitam inteiro ou texto, com
espaços nas pontas. Qualquer outro valor, vazio ou nulo vira "Não informado".
"""

MASCULINO = "Masculino"
FEMININO = "Feminino"
NAO_INFORMADO = "Não informado"


def rotulo_sexo(valor: object) -> str:
    if isinstance(valor, bool) or valor is None:
        return NAO_INFORMADO
    codigo = str(valor) if isinstance(valor, int) else str(valor).strip()
    if codigo == "1":
        return MASCULINO
    if codigo == "2":
        return FEMININO
    return NAO_INFORMADO


def dado_com_rotulo(item: dict) -> dict:
    """Mantém o código em valor e acrescenta rotulo quando o campo é sexo."""
    if item.get("campo") == "sexo":
        item["rotulo"] = rotulo_sexo(item.get("valor"))
    return item

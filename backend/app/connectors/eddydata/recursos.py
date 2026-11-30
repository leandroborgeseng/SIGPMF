"""Recursos v1 da Eddydata que este conector pode ler. Nada aqui abre rede.

Nomes de coluna e de data incremental são hipótese até a estrutura-entidade
confirmar. O contrato avisa quando uma coluna esperada some; não inventa valor.
"""

RECURSOS_V1 = (
    "unidades", "departamentos", "setores", "fichas-despesa", "programas", "acoes", "recursos",
    "empenhos", "liquidacoes", "pagamentos", "fichas-receita", "receitas",
    "contratos", "contrato-aditamentos", "contrato-fiscais", "favorecidos",
    "convenios", "emenda-parlamentars", "licitacoes", "rcms",
)
RECURSOS_ALMOX = ("posicoes-estoque", "saldos-estoque")
RECURSOS_APOIO = ("planos-plurianuais", "ppa-periodos")
RECURSOS_PERMITIDOS = frozenset(RECURSOS_V1 + RECURSOS_ALMOX + RECURSOS_APOIO)

# Segmento inteiro, ou começando por palavra + "-" / "_". "integrar" não pega "integracao".
SEGMENTOS_PROIBIDOS = (
    "integrar", "envio-integracao", "login", "token", "importar", "gerar",
    "remover", "storages", "download", "anexos", "usuario",
)

ESCOPO_OBRIGATORIO = {
    "unidades": ("ppa.id",),
    "empenhos": ("orgao.id", "exercicio.id"),
    "liquidacoes": ("orgao.id", "exercicio.id"),
    "pagamentos": ("orgao.id", "exercicio.id"),
}

# Hipótese de campo de data. Sem campo, a carga do exercício configurado é cheia.
CAMPO_INCREMENTAL = {
    "empenhos": "dataEmpenho",
    "liquidacoes": "dataLiquidacao",
    "pagamentos": "dataPagamento",
    "contratos": "dataInicio",
    "convenios": "dataInicio",
    "licitacoes": "data",
    "rcms": "data",
    "fichas-despesa": "data",
    "receitas": "data",
}

RELATIONS = {
    "unidades": "ppa,orgao",
    "departamentos": "unidade",
    "setores": "departamento",
    "fichas-despesa": "orgao,exercicio,unidade",
    "empenhos": "orgao,exercicio,favorecido,ficha,unidade",
    "liquidacoes": "orgao,exercicio,favorecido,empenho",
    "pagamentos": "orgao,exercicio,favorecido,liquidacao",
    "fichas-receita": "orgao,exercicio",
    "contratos": "favorecido",
    "contrato-aditamentos": "contrato",
    "contrato-fiscais": "contrato",
    "convenios": "favorecido",
    "licitacoes": "orgao",
    "posicoes-estoque": "unidade",
    "saldos-estoque": "posicao",
}

# O que a estrutura-entidade deve continuar anunciando. Someu, o teste avisa.
COLUNAS_ESPERADAS = {
    "unidades": ("id", "nome"),
    "empenhos": ("id", "valor"),
    "liquidacoes": ("id", "valor"),
    "pagamentos": ("id", "valor"),
    "favorecidos": ("id", "nome"),
    "contratos": ("id",),
    "convenios": ("id",),
    "emenda-parlamentars": ("id",),
    "fichas-despesa": ("id",),
}

COLUNAS_BRONZE = {
    "unidades": ("id", "codigo", "nome", "tipo", "ativo"),
    "departamentos": ("id", "codigo", "nome", "unidade_id"),
    "setores": ("id", "codigo", "nome", "departamento_id"),
    "fichas-despesa": ("id", "codigo", "descricao", "valor", "unidade_id", "orgao_id", "exercicio_id", "ano"),
    "programas": ("id", "codigo", "nome", "ano"),
    "acoes": ("id", "codigo", "nome", "programa_id", "ano"),
    "recursos": ("id", "codigo", "nome"),
    "empenhos": ("id", "numero", "valor", "data", "ano", "ficha_id", "unidade_id", "favorecido_id",
                 "orgao_id", "exercicio_id"),
    "liquidacoes": ("id", "numero", "valor", "data", "ano", "empenho_id", "unidade_id", "favorecido_id",
                    "orgao_id", "exercicio_id"),
    "pagamentos": ("id", "numero", "valor", "data", "ano", "liquidacao_id", "unidade_id", "favorecido_id",
                   "orgao_id", "exercicio_id"),
    "fichas-receita": ("id", "codigo", "descricao", "valor", "ano", "orgao_id", "exercicio_id"),
    "receitas": ("id", "codigo", "nome", "valor", "ano"),
    "contratos": ("id", "numero", "objeto", "valor", "vigencia_inicio", "vigencia_fim", "favorecido_id",
                  "aditivos", "fiscal"),
    "contrato-aditamentos": ("id", "contrato_id", "numero", "valor", "data"),
    "contrato-fiscais": ("id", "contrato_id", "nome"),
    "favorecidos": ("id", "nome", "documento", "tipo"),
    "convenios": ("id", "numero", "objeto", "valor", "vigencia_inicio", "vigencia_fim", "favorecido_id"),
    "emenda-parlamentars": ("id", "numero", "autor", "valor", "ano", "objeto"),
    "licitacoes": ("id", "numero", "objeto", "valor", "ano"),
    "rcms": ("id", "numero", "objeto", "valor", "ano"),
    "posicoes-estoque": ("id", "codigo", "nome", "unidade_id"),
    "saldos-estoque": ("id", "posicao_id", "quantidade", "valor"),
}

PROIBIDAS = frozenset({
    "cpf", "telefone", "email", "responsavel", "senha", "token", "documento_saude",
})

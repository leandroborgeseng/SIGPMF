"""Recursos v1 da Eddydata que este conector pode ler. Nada aqui abre rede.

Nomes de coluna e de data incremental são hipótese até a estrutura-entidade
confirmar. O contrato avisa quando uma coluna esperada some; não inventa valor.
"""

RECURSOS_V1 = (
    "unidades", "departamentos", "setores", "fichas-despesa", "programas", "acoes", "recursos",
    "empenhos", "reservas-dotacao", "reserva-dotacao-itens", "reserva-dotacao-estornos",
    "liquidacoes", "pagamentos", "fichas-receita", "receitas",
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

# Grafia conferida no 500 de produção (01/12): fichas pedem underscore;
# empenho e contrato pedem ponto. Não inverter.
# departamentos e setores: GET de 02/12 sem filtro devolve 500 citando orgao.id.
# O laço é o mesmo de contratos: um par por órgão descoberto.
# programas e acoes: auditoria GET 02/12. O ppa.id sai dos planos e períodos
# que a descoberta já lê. Não há id fixo.
ESCOPO_OBRIGATORIO = {
    "unidades": ("ppa.id",),
    "departamentos": ("orgao.id",),
    "setores": ("orgao.id",),
    "programas": ("ppa.id",),
    "acoes": ("ppa.id",),
    "empenhos": ("orgao.id", "exercicio.id"),
    "liquidacoes": ("orgao.id", "exercicio.id"),
    "pagamentos": ("orgao.id", "exercicio.id"),
    "contratos": ("orgao.id",),
    "convenios": ("orgao.id",),
    "licitacoes": ("orgao.id",),
    "rcms": ("orgao.id", "exercicio.id"),
    "fichas-despesa": ("orgao_id", "exercicio_id"),
    "fichas-receita": ("orgao_id", "exercicio_id"),
    "receitas": ("exercicio.id",),
    "reservas-dotacao": ("orgao.id", "exercicio.id"),
}

# Auditoria GET 02/12: respondem sem filtro. orgao.id e exercicio.id quebram
# vários destes. O conector recusa os dois, nas duas grafias.
SEM_ESCOPO = frozenset({
    "recursos",
    "contrato-aditamentos",
    "contrato-fiscais",
    "favorecidos",
    "emenda-parlamentars",
    "posicoes-estoque",
    "planos-plurianuais",
    "ppa-periodos",
})

# saldos-estoque: 500 createQueryBuilder em toda variante. Defeito da API,
# não falta de filtro. Fora da carga padrão enquanto o almox está desligado;
# com o almox ligado, a carga pula o recurso.
MOTIVO_SALDOS_ESTOQUE = (
    "saldos-estoque ignorado: a API responde 500 createQueryBuilder "
    "(defeito da origem, auditoria GET 02/12)"
)
IGNORADOS = {"saldos-estoque": MOTIVO_SALDOS_ESTOQUE}

# Campo de data real, quando a estrutura ou a consulta de 01/12 confirmou.
# Sem campo, a carga do exercício configurado é cheia.
CAMPO_INCREMENTAL = {
    "empenhos": "data_empenho",
    "liquidacoes": "dataLiquidacao",
    "pagamentos": "dataPagamento",
    "contratos": "data_inicio",
    "convenios": "dataInicio",
    "licitacoes": "data",
    "rcms": "data",
    "fichas-despesa": "data_cadastro",
    "receitas": "data",
    "reservas-dotacao": "data_cadastro",
    "reserva-dotacao-itens": "data_reserva",
    "reserva-dotacao-estornos": "data_estorno",
}

# Contrato não tem relação favorecido/fornecedor: o 500 cita
# "Relation with property path fornecedor in entity was not found".
# O id do fornecedor é o campo plano fornecedor_id.
# GET 04/12: departamentos não tem relation "unidade"; setores não tem
# "departamento". Pedir qualquer uma devolve 500 ("Relation with property
# path … was not found."). Com só orgao.id as duas respondem 200.
# Por isso departamentos e setores não entram aqui.
RELATIONS = {
    "unidades": "ppa,orgao",
    "fichas-despesa": "exercicio",
    "empenhos": "orgao,exercicio,favorecido,ficha,contrato",
    "liquidacoes": "orgao,exercicio,favorecido,empenho",
    "pagamentos": "orgao,exercicio,favorecido,liquidacao",
    "fichas-receita": "orgao,exercicio",
    "contratos": "licitacao",
    "contrato-aditamentos": "contrato",
    "contrato-fiscais": "contrato",
    "convenios": "favorecido",
    "licitacoes": "orgao",
    "reservas-dotacao": "exercicio,licitacao,orgao",
    "reserva-dotacao-itens": "reserva,ficha",
    "posicoes-estoque": "unidade",
    "saldos-estoque": "posicao",
}

# O que a estrutura-entidade deve continuar anunciando. Someu, o teste avisa.
COLUNAS_ESPERADAS = {
    "unidades": ("id", "nome"),
    "empenhos": ("id", "valor_empenho", "data_empenho", "processo", "contrato_id", "historico", "tipo_empenho"),
    "liquidacoes": ("id", "valor"),
    "pagamentos": ("id", "valor"),
    "favorecidos": ("id", "nome", "cpf_cnpj"),
    "contratos": ("id", "valor_contrato", "data_inicio", "data_termino", "fornecedor_id"),
    "convenios": ("id",),
    "emenda-parlamentars": ("id",),
    "fichas-despesa": ("id", "orgao_id", "exercicio_id"),
    "reservas-dotacao": ("id", "processo", "licitacao_id"),
    "reserva-dotacao-itens": ("id", "reserva_id", "valor_reservado"),
    "reserva-dotacao-estornos": ("id", "reserva_item_id", "valor_estorno"),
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
                 "orgao_id", "exercicio_id", "processo", "contrato_id", "historico", "tipo_empenho"),
    "liquidacoes": ("id", "numero", "valor", "data", "ano", "empenho_id", "unidade_id", "favorecido_id",
                    "orgao_id", "exercicio_id"),
    "pagamentos": ("id", "numero", "valor", "data", "ano", "liquidacao_id", "unidade_id", "favorecido_id",
                   "orgao_id", "exercicio_id"),
    "fichas-receita": ("id", "codigo", "descricao", "valor", "ano", "orgao_id", "exercicio_id"),
    "receitas": ("id", "codigo", "nome", "valor", "ano"),
    "contratos": ("id", "numero", "objeto", "valor", "vigencia_inicio", "vigencia_fim", "favorecido_id",
                  "fornecedor_id", "processo", "licitacao_id", "aditivos", "fiscal"),
    "reservas-dotacao": ("id", "processo", "licitacao_id", "orgao_id", "exercicio_id", "tipo_reserva",
                         "ativo", "data", "ano"),
    "reserva-dotacao-itens": ("id", "reserva_id", "ficha_id", "valor_reservado", "data_reserva", "ano"),
    "reserva-dotacao-estornos": ("id", "reserva_item_id", "valor_estorno", "data_estorno"),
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

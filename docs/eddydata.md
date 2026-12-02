# Eddydata (AdministrativoAPI), somente GET

Conector de leitura do ERP administrativo. O molde é o da SIL: allowlist antes da rede,
throttle, backoff e log sem segredo. Não grava cidadão. Não lê saúde nem folha.

## O que esta entrega não faz

Não grava `EDDYDATA_BASE_URL`, `EDDYDATA_SUBDOMINIO` nem o token em Coolify ou em qualquer
outro ambiente. Sem essas duas primeiras variáveis o conector fica desligado. Não há host
padrão no código e não há troca automática entre produção e homologação.

O fato validado em 30/11/2026 (produção `https://eddydata-api.franca.sp.gov.br`, subdomínio
`franca`, cidade `1`) fica aqui só como referência para quem opera. A homologação está no
estudo da mesma data, fora deste repositório, e só entra com `EDDYDATA_USAR_HOMOLOG=true`.

## Variáveis

| Variável | Papel |
|---|---|
| `EDDYDATA_BASE_URL` | Base de produção. Vazia = desligado. |
| `EDDYDATA_SUBDOMINIO` | Subdomínio da produção. Vazio = desligado. Vai para `ambiente_origem` (até 20 caracteres). |
| `EDDYDATA_TOKEN` | JWT. Não tem valor neste repositório. |
| `EDDYDATA_CIDADE` | Padrão `1`. |
| `EDDYDATA_ASSINATURA` | `auto` (padrão), `infinity` ou `nenhuma`. |
| `EDDYDATA_USAR_HOMOLOG` | `true` usa só a homologação. |
| `EDDYDATA_BASE_URL_HOMOLOG` / `EDDYDATA_SUBDOMINIO_HOMOLOG` | Par da homologação. Sem fallback. |
| `EDDYDATA_REQ_POR_S` | Padrão 2. |
| `EDDYDATA_LIMITE_PAGINA` | Padrão 200, teto 1000. |
| `EDDYDATA_EXERCICIOS_ATRAS` | Padrão 1: quantos anos anteriores ao corrente entram na janela. |
| `EDDYDATA_EXERCICIOS_FRENTE` | Padrão 1: quantos anos seguintes ao corrente entram na janela. |
| `EDDYDATA_CARREGAR_ALMOX` | `true` inclui estoque na carga. Fora isso, o estoque só está na allowlist. |

## Autenticação e página

`Authorization: JWT <token>`, `agora` em segundos e `codigo` bcrypt. Com `id` 0 a palavra
assinada é `Infinity`. `auto` tenta isso e, num único 401, tenta sem `codigo`. O segundo 401
para. Token com `exp` vencido é recusado antes da rede.

A lista começa na página 1. As páginas 0 e 1 devolvem os mesmos itens, então a 0 não é
pedida. A parada usa `last`, `totalPages` e o tamanho real de `content`. `numberOfElements`
é o total geral, não o tamanho da página. Lista pura também é aceita. `GET /{id}` não entra
na carga. `estrutura-entidade` alimenta o aviso de coluna sumida.

Um 500 com “Condições obrigatórias não satisfeitas” não repete. Outro 500 continua erro.
`saldos-estoque` é a exceção: a auditoria GET 02/12 viu 500 `createQueryBuilder` em toda
variante, defeito da API. Com o almox ligado, a amostra e a carga completa pulam esse
recurso, gravam o motivo na execução e seguem. Sem o almox, ele nem entra na carga.

Filtros confirmados pela auditoria GET 02/12. A grafia é a da API.

| Recurso | Filtro |
| --- | --- |
| `unidades`, `programas`, `acoes` | `ppa.id`, dos planos e períodos que a descoberta já lê |
| `departamentos`, `setores`, `contratos`, `convenios`, `licitacoes` | `orgao.id` |
| `empenhos`, `liquidacoes`, `pagamentos`, `rcms` | `orgao.id` e `exercicio.id` |
| `reservas-dotacao` | `orgao.id` e `exercicio.id` (a janela de exercício) |
| `fichas-despesa`, `fichas-receita` | `orgao_id` e `exercicio_id` |
| `receitas` | só `exercicio.id` |
| `reserva-dotacao-itens` | `reserva.id` |
| `reserva-dotacao-estornos` | `reserva_item.id` |
| `recursos`, `contrato-aditamentos`, `contrato-fiscais`, `favorecidos`, `emenda-parlamentars`, `posicoes-estoque`, `planos-plurianuais`, `ppa-periodos` | sem filtro; `orgao.id` e `exercicio.id` são proibidos |

O id do exercício não segue o ano depois de 2023 (2026=97, 2027=102). O mapa
id→ano sai de `relations=exercicio` em registros recentes e do que o PPA anunciar. O conector
não calcula o id a partir do ano.

Com os padrões de `EDDYDATA_EXERCICIOS_ATRAS` e `EDDYDATA_EXERCICIOS_FRENTE`, a janela de
exercício é o ano corrente, um para trás e um para frente. Em 2026 isso é 2025–2027: o
exercício de 2027 entra na descoberta quando a API anuncia o ano. O id continua o da API.

Consulta só com igualdade e `$in` (e os `$op` de faixa, como `$ge`). `like` e `ilike`
devolvem zero e são recusados antes da rede. CNPJ entra em `cpf_cnpj` só com 14 dígitos.
Contrato não tem relação `fornecedor` nem `favorecido`: o id é o campo plano `fornecedor_id`.
Empenho usa `valor_empenho`, `data_empenho`, `processo`, `contrato_id`, `historico` e
`tipo_empenho`. Anulação chega como empenho negativo, no mesmo número; o líquido é a soma.
Reserva de dotação (`reservas-dotacao`, itens e estornos) não tem contrato nem favorecido.
A líquida é itens menos estornos. O vínculo com o contrato é a licitação ou o processo.

## Privacidade

Unidade na prata: id, código, nome, tipo, ativo. Favorecido: id, nome ou razão, documento e
tipo. CPF de pessoa física fica mascarado (`***.456.789-**`). O painel mostra “pessoa física”,
sem nome e sem documento. Log: método, caminho modelo, status, tentativa e duração.

TLS usa o intermediário Certum em `backend/app/connectors/_certs/certum_dv_tls_g2_r39.pem`.
`verify=False` não existe neste conector.

## Agenda e migration

`0055_eddydata` revisa `0054` e cria a prata. `0056_eddydata_ajuste` revisa `0055` e só
adiciona: processo, contrato, histórico e tipo no empenho; fornecedor, processo e licitação
no contrato; tabelas da reserva de dotação. A agenda `eddydata` nasce às 06:10, desligada,
ordem 12. A janela padrão
termina às 06:00, então 06:10 não dispara sozinho até a janela incluir esse minuto. Com a
agenda desligada, a amostra também fica pausada (regra já existente da plataforma): ligar o
item libera a amostra; o horário continua fora da janela.

O downgrade não remove tabela nem linha.

## Ouro

`/painel/eddydata` mostra orçado (ficha do ano), empenhado, liquidado e pago no mesmo
período do ano anterior, por secretaria. A secretaria vem do de-para editável no card
Conectores; sem de-para, vale o nome da unidade. Contratos a vencer em 30, 60 e 90 dias
(e vencidos há até 90) usam o selo de prazo. Emendas e convênios entram sem documento.

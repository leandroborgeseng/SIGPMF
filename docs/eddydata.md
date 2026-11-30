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
| `EDDYDATA_EXERCICIOS_ATRAS` | Padrão 1: ano corrente e o anterior. |
| `EDDYDATA_CARREGAR_ALMOX` | `true` inclui estoque na carga. Fora isso, o estoque só está na allowlist. |

## Autenticação e página

`Authorization: JWT <token>`, `agora` em segundos e `codigo` bcrypt. Com `id` 0 a palavra
assinada é `Infinity`. `auto` tenta isso e, num único 401, tenta sem `codigo`. O segundo 401
para. Token com `exp` vencido é recusado antes da rede.

A lista para em `last == true` ou `content` vazio. A primeira página diz se o índice começa
em 0 ou em 1. Lista pura também é aceita. `GET /{id}` não entra na carga: a página traz as
relações. `estrutura-entidade` alimenta o aviso de coluna sumida.

Um 500 com “Condições obrigatórias não satisfeitas” não repete. O texto cita o filtro (`ppa.id`,
`orgao.id`, `exercicio.id`). Os ids saem de `planos-plurianuais` e `ppa-periodos` (e, se
precisar, da unidade já filtrada por PPA). `orgao.id=1` e `exercicio.id=1` não são chutados.

## Privacidade

Unidade na prata: id, código, nome, tipo, ativo. Favorecido: id, nome ou razão, documento e
tipo. CPF de pessoa física fica mascarado (`***.456.789-**`). O painel mostra “pessoa física”,
sem nome e sem documento. Log: método, caminho modelo, status, tentativa e duração.

TLS usa o intermediário Certum em `backend/app/connectors/_certs/certum_dv_tls_g2_r39.pem`.
`verify=False` não existe neste conector.

## Agenda e migration

`0055_eddydata` revisa `0054`. A head da `main` em 30/11/2026 era `0054`; o PR 101 não
reservou `0055`. A agenda `eddydata` nasce às 06:10, desligada, ordem 12. A janela padrão
termina às 06:00, então 06:10 não dispara sozinho até a janela incluir esse minuto. Com a
agenda desligada, a amostra também fica pausada (regra já existente da plataforma): ligar o
item libera a amostra; o horário continua fora da janela.

O downgrade não remove tabela nem linha.

## Ouro

`/painel/eddydata` mostra orçado (ficha do ano), empenhado, liquidado e pago no mesmo
período do ano anterior, por secretaria. A secretaria vem do de-para editável no card
Conectores; sem de-para, vale o nome da unidade. Contratos a vencer em 30, 60 e 90 dias
(e vencidos há até 90) usam o selo de prazo. Emendas e convênios entram sem documento.

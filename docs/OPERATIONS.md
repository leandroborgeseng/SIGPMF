# Operação

## Variáveis (`.env`, a partir do `.env.example`)
| Variável | Uso |
|---|---|
| APP_ENV | `dev`/`test`/`prod`. **Ausente = `prod`.** Docs só em dev. Carga pela tela (`POST /api/conectores/{id}/executar` e `POST /api/conectores/demo/executar`) só com `dev` ou `test`; fora disso as rotas respondem 404 |
| DOCS_HABILITADO | `true` liga `/api/docs` (só com APP_ENV=dev) |
| HTTP_PORT | porta publicada do frontend |
| POSTGRES_DB / POSTGRES_USER / POSTGRES_PASSWORD | banco interno (sem porta no host) |
| JWT_SECRET / JWT_EXPIRA_MINUTOS | assinatura e validade do token |
| LOGIN_MAX_FALHAS_USUARIO / LOGIN_MAX_FALHAS_IP / LOGIN_JANELA_MIN | limite de falhas do `POST /api/auth/login` (opcionais; padrão 5 por usuário, 20 por IP, janela de 15 min) |
| FORWARDED_ALLOW_IPS | redes de quem pode mandar `X-Forwarded-*` ao uvicorn. O compose já define o padrão (loopback + faixas privadas do Docker/Coolify); nunca `*` |
| SIGPMF_CHAVE_HASH_SEGREDO | **obrigatório fora de `APP_ENV=test`** (mínimo 32 caracteres; gere com `openssl rand -hex 32`). Segredo do HMAC-SHA256 da `chave_hash` da prata do modelo (`silver.procedencia_valor`, `silver.cidadao_empresa`). Sem ele o backend não sobe e a prata do modelo não calcula chave. Nunca vai para log nem para o `repr` da configuração. Trocar o segredo muda todas as chaves: só com recálculo planejado |
| ADMIN_EMAIL / ADMIN_PASSWORD | primeiro admin (criado só se não houver usuários) |
| CPF_REVEAL_PERFIS | perfis que revelam CPF (padrão `admin_lgpd`) |
| REVELAR_MOTIVO_MIN / REVELAR_CPF_SEGUNDOS | motivo mínimo (10) e tempo até remascarar (60 s) |
| AMOSTRA_LIMITE / LOTE_TAMANHO | linhas por tabela na amostra (100) e tamanho do lote |
| SQLSERVER_HOST/PORT/DATABASE/USER/PASSWORD/TIMEOUT | origem SQL Server (somente leitura) |
| SQLSERVER_DATABASE_IPTU / _DIVIDA / _FINANCEIRO | banco de origem de cada conector tributário (vazio = SQLSERVER_DATABASE) |
| FINANCEIRO_EXERCICIO_MIN | `Financeiro_Exercicio` só a partir deste exercício (vazio = atual e anterior); o recorte entra em toda consulta, contagem e conferência |
| AGENDA_HABILITADA | `true` liga a agenda das cargas completas no backend (padrão `false`; nunca roda com `APP_ENV=test`) |
| AGENDA_JANELA | horário em que a agenda pode **iniciar** cargas, `HH:MM-HH:MM` no fuso da agenda (padrão `00:00-06:00`; `00:00-24:00` = o dia todo; `22:00-06:00` atravessa a meia-noite). Uma carga iniciada na janela termina mesmo depois dela |
| SIGPMF_EDUCACAO_JANELA_NOTURNA | `true` (padrão): `POST /api/educacao/conector/completa` só inicia dentro da `AGENDA_JANELA`, como antes. Vale para a carga manual (`POST /api/educacao/conector/completa`), para a agenda da educação e para o "Executar agora" dela. Só `false` explícito (sem diferenciar maiúsculas, espaços nas pontas ignorados) desliga; ausente, vazio ou qualquer outro valor mantém ligada. `false`: a janela deixa de bloquear a carga completa da educação; amostra com sucesso, perfil ADMIN e auditoria continuam obrigatórios, lote e pausa não mudam, e a execução grava no log (WARNING) e na auditoria (`janela_ignorada: true`, `fora_da_janela`) que a janela foi ignorada e se a carga rodou fora dela. Em qualquer modo, uma segunda carga completa com outra `em_andamento` recebe 409. Não afeta o SEI. Para reverter, volte para `true` |
| SIGPMF_EDUCACAO_ORFA_MIN | minutos sem batida (padrão `30`) para o ADMIN poder marcar como `falha` uma carga completa da educação presa em `em_andamento`. A carga atualiza `execucoes.atualizado_em` a cada lote. `POST /api/educacao/conector/execucoes/{id}/marcar-falha` (id numérico, só ADMIN, auditado) faz um UPDATE atômico com WHERE em status e batida; 409 se a batida é recente ou se não está em andamento. `POST /api/educacao/conector/cancelar` (só ADMIN, auditado; 409 sem carga em andamento) pede o cancelamento: a carga para no fim do lote atual com status `cancelada`, mantém o que já gravou e o checkpoint. Depois de qualquer um dos dois, uma nova carga completa pode começar. **Atenção:** `/cancelar` numa execução órfã (processo morto, ainda `em_andamento`) devolve 200 e só grava o pedido, sem efeito, porque não há processo para ler o pedido. Nesse caso use `marcar-falha` (depois de N min sem batida) ou `POST /api/conectores/educacao/execucoes/{id}/interromper` (sem processo vivo) |
| SIGPMF_GESTAOESCOLAR_PAUSA_LOTE_MS | pausa entre lotes da carga completa da educação, em ms (padrão `0` = sem pausa, igual ao comportamento anterior). Vazio, negativo ou inválido vira `0` com WARNING no log, e a carga roda normalmente. A pausa dorme em fatias de 100 ms checando o cancelamento (o `/cancelar` tem efeito durante a pausa) e grava a batida antes, a cada ~1 s e depois, então uma pausa longa não faz a execução parecer órfã. Não pausa depois do último lote. Sugestão para carga em horário comercial: `2000` |
| (educação) trava e órfãs | No máximo uma carga completa da educação `em_andamento`: o índice único parcial `uq_execucoes_educacao_completa_em_andamento` (migração 0025) recusa a segunda com 409 auditado, e a carga segura o advisory lock do sistema `GESTAOESCOLAR` (mesma chave da CC12) enquanto roda. Por isso, no startup a rotina `interromper_orfas` também marca como `interrompida` a completa da educação sem processo vivo, e `POST /api/conectores/educacao/execucoes/{id}/interromper` (ADMIN, motivo obrigatório, auditado) atende a educação com as mesmas regras dos outros conectores. A batida (`atualizado_em`) é gravada a cada lote, durante a pausa e a cada 30 s na etapa final (prata). O fim da carga só grava o status se a execução ainda está `em_andamento`, sem sobrescrever uma interrompida, cancelada ou marcada como falha |
| AGENDA_FUSO | fuso dos horários (padrão `America/Sao_Paulo`) |
| AGENDA_INTERVALO_S | de quanto em quanto tempo a agenda confere se há carga a iniciar (padrão 60 s) |
| AGENDA_PULAR_SEM_MUDANCA | `true` (padrão): antes de ler, compara `COUNT(*)` e `MAX(campo incremental)` de cada tabela com a última carga bem-sucedida; igual = "Sem mudança na origem", nada é lido nem reconstruído |
| AGENDA_TENTATIVAS / AGENDA_REESPERA_MIN | falha tenta de novo depois de `REESPERA_MIN` (30) até `TENTATIVAS` (3) vezes no dia |
| AGENDA_COMPLETA_DIAS | padrão **0**: a **primeira** execução agendada de cada conector (sem `ultima_completa_em`) é **completa**; depois a agenda faz **só incremental** e nunca outra completa (outras completas só manualmente por ADMIN, auditadas). Com N > 0 volta o modo antigo: completa a cada N dias e na primeira vez (máx. 90), **exceto a educação, que na agenda roda sempre incremental, mesmo com N > 0** (a completa da educação é só manual, por ADMIN) |
| CARGA_INCREMENTAL_MARGEM_H | a incremental lê desde a maior data de alteração já gravada na bronze menos esta margem (padrão 24 h) |
| AGENDA_ESPERA_MAX_H | quanto a agenda espera uma carga terminar antes de seguir (padrão 20 h) |
| SMTP_HOST / SMTP_PORT / SMTP_USUARIO / SMTP_SENHA / SMTP_STARTTLS / ALERTA_DE / ALERTA_PARA | e-mail de alerta quando uma carga da agenda falha (opcional; sem `SMTP_HOST` só fica na tela e na auditoria) |
| SIGPMF_BACKUP_B2 | `true` faz `pg_dump` custom e envia ao B2 antes do `alembic upgrade head`. Ausente ou qualquer outro valor deixa desligado (o boot de hoje). Variáveis e a falha estão em "Backup automático, antes da migração" |

## Prata do modelo (PR-03, migração 0030)
- **Antes do deploy:** crie `SIGPMF_CHAVE_HASH_SEGREDO` no ambiente (Coolify/Railway). Sem ela o backend recusa subir.
- **Downgrade da 0030 é destrutivo (R2 do QA #48):** apaga as tabelas `silver.procedencia_valor` (origem/procedência dos valores), `silver.cidadao_empresa` e `silver.empresa`, e as colunas novas de `silver.vinculos`. Faça backup antes e não rode o downgrade em produção sem decisão do Tech Lead/Leandro; os dados só voltam reprocessando a bronze.

## Backup e restore

### Manual
```bash
docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > backups/sigpmf-$(date +%F).dump
docker compose exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists' < backups/ARQUIVO.dump
```
`backups/` está no `.gitignore`. O volume `pgdata` persiste entre `down`/`up` (não use `down -v` em produção).

O `pg_restore --clean` do comando manual apaga objetos no banco em que roda. No banco de produção, só com decisão do Leandro.

### Automático, antes da migração (B2)

O boot do backend roda `python -m scripts.backup_antes_migracao` e, só com saída 0, `alembic upgrade head` (`backend/Dockerfile`). O backup fica desligado até `SIGPMF_BACKUP_B2` ser exatamente `true` (maiúsculas não importam; `1`, `yes` e vazio deixam desligado). Desligado, o script não lê o banco, não chama `pg_dump` e não fala com o B2. A migração segue como hoje.

Ligado, o script faz `pg_dump -Fc` (formato custom) do `DATABASE_URL` e envia o arquivo ao bucket S3 do Backblaze B2 antes de qualquer `alembic`. Cada execução grava uma chave nova: `sigpmf/pre-migrate/sigpmf-<UTC>-<sha ou sem-sha>-<sufixo>.dump`. O script não lista o bucket para apagar e não envia DeleteObject. Um multipart que falha no meio é abortado, porque não chegou a ser um backup concluído. O arquivo local temporário sai do container nos dois casos.

Se `SIGPMF_BACKUP_B2=true` e faltar variável, o `pg_dump` falhar ou o envio falhar, o processo sai 1 com a mensagem `a migração não vai rodar`. O `&&` do Dockerfile não chega no `alembic`. O container não sobe. A migração não roda sem um dump novo no B2.

| Variável | Com o backup ligado | Valor |
|---|---|---|
| `SIGPMF_BACKUP_B2` | liga o recurso | só `true`. Ausente ou outro valor = desligado |
| `SIGPMF_BACKUP_B2_KEY_ID` | obrigatória | keyID da application key do B2. Só no Coolify |
| `SIGPMF_BACKUP_B2_APPLICATION_KEY` | obrigatória | application key do B2. Só no Coolify |
| `SIGPMF_BACKUP_B2_BUCKET` | obrigatória | `ServidoresVPS` |
| `SIGPMF_BACKUP_B2_ENDPOINT` | opcional | padrão `s3.us-east-005.backblazeb2.com`. Com esquema, só `https` |
| `SIGPMF_BACKUP_B2_REGION` | opcional | padrão `us-east-005`, a região de `s3.<região>.backblazeb2.com` |
| `SIGPMF_BACKUP_B2_PREFIX` | opcional | padrão `sigpmf/pre-migrate/`. Fica ao lado dos backups do Coolify; este script não apaga os de lá |
| `SIGPMF_BACKUP_B2_TIMEOUT_S` | opcional | padrão 3600, entre 30 e 86400. Vazio usa o padrão. Texto inválido com o backup ligado aborta o boot |
| `SIGPMF_BACKUP_DIR` | opcional | diretório absoluto e gravável para o dump local. Vazio = temporário do container. O arquivo é removido depois do envio |
| `SIGPMF_BACKEND_START_PERIOD` | opcional | padrão `20s`, o de hoje. Com o backup ligado, use um valor que caiba o dump e o envio (ex.: `60m`) |

A keyID e a application key não entram no repositório, no `.env` versionado nem em chat. O `.env.example` deixa a flag em `false` e o resto vazio. O compose declara os nomes com padrão vazio: o Coolify só repassa variável declarada, e vazio mantém o backup desligado.

A imagem instala `postgresql-client-16`. Com o backup ligado, `pg_dump` e `pg_restore` precisam ser 16 ou mais novos (o servidor é 16). Cliente ausente ou mais velho aborta o boot antes da migração.

Enquanto o backup roda, o uvicorn ainda não escuta. O healthcheck só passa depois da migração. Com o backup desligado o tempo de subida não muda. Com ele ligado, o timeout de deploy do Coolify e `SIGPMF_BACKEND_START_PERIOD` precisam cobrir o dump e o envio. Se o deploy for interrompido no meio, a migração não rodou. Objeto já fechado no B2 permanece. O boot seguinte grava outra chave.

O cliente HTTP não usa `HTTP_PROXY` do ambiente. O upload é path-style em `https://<endpoint>/<bucket>/<chave>`, que aceita o nome `ServidoresVPS`.

### Restore fora de produção

`python -m scripts.restaurar_backup` (diretório `backend/`, cliente PostgreSQL 16+ no PATH) não lê `DATABASE_URL` e não apaga objeto no B2. O nome do banco de destino termina com `_test`, `_ensaio`, `_restore` ou `_descartavel`. O host precisa ser `localhost`, `127.0.0.1` ou `::1`, salvo com `--permitir-host-remoto` (o nome do banco continua obrigatório). A URL pode ir em `--destino` ou em `SIGPMF_RESTORE_DATABASE_URL` (a variável de ambiente não aparece na linha de comando).

```bash
# o banco descartável já existe e está vazio
SIGPMF_RESTORE_DATABASE_URL='postgresql://USUARIO:SENHA@127.0.0.1:5432/sigpmf_ensaio' \
  python -m scripts.restaurar_backup --arquivo backups/sigpmf-AAAA.dump

# baixa uma chave do B2. Usa KEY_ID, APPLICATION_KEY, BUCKET e, se quiser, ENDPOINT/REGION/PREFIX.
# SIGPMF_BACKUP_B2=true não é necessário aqui.
SIGPMF_RESTORE_DATABASE_URL='postgresql://USUARIO:SENHA@127.0.0.1:5432/sigpmf_ensaio' \
  python -m scripts.restaurar_backup --chave 'sigpmf/pre-migrate/sigpmf-....dump'
```

Saída 0 restaura e imprime `restore ok`. Saída 2 recusa destino ou argumento e não chama `pg_restore`. Saída 1 é falha de arquivo, download ou `pg_restore`. `--sobrescrever` acrescenta `--clean --if-exists` e apaga objetos nesse banco descartável antes de recriar. Sem a flag, banco que já tem as tabelas falha e fica como está.

Ensaio local, sem B2 e sem o Postgres do SIGPMF:

```bash
SIGPMF_PYTHON=/caminho/do/venv/bin/python scripts/ensaiar_restore_backup.sh
```

O script sobe um cluster temporário em `/tmp`, grava uma linha sintética, recusa um destino chamado `sigpmf`, restaura em `sigpmf_ensaio`, confere a linha e apaga o cluster.

## Operação
- Saúde: `curl http://localhost:$HTTP_PORT/api/health` → `{"status":"ok","db":"ok","versao":...}` (503 se o banco cair).
- Logs: `docker compose logs -f backend` (CPF nunca é logado).
- Execuções: tela Conectores ou `controle.execucoes`/`controle.logs`.
- Uma carga que falha no meio fica `falha`; reexecutar retoma sem duplicar (lotes confirmados, dedupe por hash).
- Publicação (Coolify/Railway) só com OK do Leandro.

## Agenda das cargas (AG1–AG6)
- Tela **Conectores → Agenda das cargas**: horário de cada conector, ligar/desligar, próxima execução, última carga (com o
  motivo) e linha do tempo das últimas 24 h. Todos os perfis veem; só `admin` altera e usa **Executar agora** (auditado).
- A agenda usa a mesma carga completa da tela: mesma trava por conector, checkpoint, pausa entre lotes, limite de disco e
  auditoria (usuário `agenda`). **Uma carga por vez**, na ordem da tabela; a próxima só começa quando a anterior termina.
- Só repete cargas já liberadas: o conector precisa de uma amostra com sucesso (senão fica "Não liberada").
- Homologação: `AGENDA_HABILITADA=true` e `AGENDA_JANELA=00:00-24:00`. Produção: `AGENDA_JANELA=00:00-06:00`.
- Só um processo agenda (trava `agenda:lider`); com mais de um worker, os outros ficam de reserva.

## Contagens automáticas (PR-07, J1–J4)
- Agenda: item `contagens`, **05:45** no fuso da agenda (`AGENDA_FUSO`, padrão America/Sao_Paulo), depois das cargas
  da noite e dentro da `AGENDA_JANELA` de produção (`00:00-06:00`). Nasce **desligado** (migração 0034), como os
  demais; ligar pela tela da agenda (admin, auditado). Também roda por `POST /api/contagens/executar` (admin).
- Login: só `SQLSERVER_CONTAGENS_USER` / `SQLSERVER_CONTAGENS_PASSWORD` (permissão mínima, só SELECT). Sem eles a
  execução fica `recusada` (`login_contagens_ausente`); nunca usa o `SQLSERVER_USER`. Login com escrita/DDL/admin é
  recusado por banco (`login_nao_minimo`).
- Grava só agregados (`controle.contagem_resultado`, com hash do SQL). Falhas com código fixo (`base_inacessivel`,
  `consulta_falhou`, `sql_recusado`, `resultado_nao_agregado`); um banco com falha não para os outros.
- Consultas com nome de tabela a confirmar (Q1, Q5, Q6, Q8, Q11) ficam desligadas até o DBA confirmar:
  `CONTAGENS_ATIVAS=Q1,Q11,...` liga só as listadas. Q2–Q4 foram removidas (leem o Geral, catalogado "não ler").
- J4: CPFs repetidos só com `CONTAGENS_CPF_REPETIDO_LIMIAR` (padrão 50) ou mais ocorrências, no máximo
  `CONTAGENS_CPF_REPETIDO_TOP` (padrão 100) por tabela. Leitura só `admin_lgpd`
  (`GET /api/contagens/{id}/cpfs-repetidos`), auditada.

## Chat de dados
Página **Chat de dados** (`POST /api/chat`, autenticado). O modelo não escreve SQL: devolve uma consulta do catálogo (carga) ou uma consulta estruturada (entidade, filtros, agrupamento, métrica, ordenação, limite). O backend valida entidade, campo, operador e o tipo do valor, monta um SELECT parametrizado e executa em transação somente leitura, com limite de 50 linhas e `statement_timeout` de 8s. A resposta traz fonte, filtros e data da carga fora do texto. Sem chave, ou com o LiteLLM fora, a rota responde 503 sem stack.

O catálogo das entidades é lido do schema (`bronze`, `silver`, `gold`, `ref`) e do comentário da tabela ou da coluna. Na subida da API, quando a lista de tabelas muda ou uma carga nova grava `controle.execucoes`, e no máximo a cada 3 minutos. Tabela ou campo novo passa a responder sem código novo. Sem comentário, a descrição é o nome legível. O prompt vai em duas etapas: primeiro só o resumo (id e descrição); depois os campos apenas das entidades escolhidas.

| Variável | Uso |
|---|---|
| `LITELLM_BASE_URL` | URL base do LiteLLM, sem barra no fim. O backend chama `{LITELLM_BASE_URL}/v1/chat/completions` |
| `LITELLM_MODEL` | nome do modelo |
| `LITELLM_API_KEY` | chave. Só no Coolify. O cliente manda apenas `Authorization: Bearer` |
| `LITELLM_TIMEOUT_S` | opcional, padrão 30 (entre 5 e 120). Não crie a variável vazia |

Consultas de carga: última carga de uma fonte, empresas na última carga (SIL ou ISS) e registros por fonte (bronze, prata, ouro, pendentes). A consulta estruturada alcança as tabelas de negócio carregadas. Três delas têm nome estável: `folha_senior` (folha vigente — último mês comum do portal; o Senior ainda não tem tabela própria), `folha_legada` (histórico) e `empresas` / `divida`. As demais entram como `schema.tabela`. CPF, documento e colunas do mesmo tipo não estão no catálogo e o CPF é removido da resposta. Tabelas internas (usuário, sessão, auditoria, parâmetro, segredo) não entram.

Escopo: admin e vínculo `TODAS` veem tudo o que a regra do domínio libera. Nos demais, a carga e cada entidade com domínio (folha, tributos, saúde, educação, cemitério, SEI) seguem a secretaria dona, a mesma de `escopo_do_usuario`. Campo sensível (nome, contato, endereço, saúde) só sai para quem já vê aquele domínio. Entidade nova, sem domínio reconhecido pelo nome, responde só com um número agregado (sem lista e sem agrupamento) até ter regra explícita. Na folha, nome e valor individual — e também o agregado — usam o vínculo: sem vínculo, recusa; com vínculo, só as secretarias dele. Cada pergunta grava `chat_consulta` na auditoria (pergunta sem CPF, consulta estruturada, usuário, resultado resumido, recusa).

## Variáveis numéricas no Coolify (nota do Tester, #45)
- **Nunca crie uma variável numérica vazia** no Coolify (porta, limite, timeout, limiar…). Valor vazio não vira o
  padrão: a validação falha e o backend **não sobe** (ex.: `SIGPMF_RELEITURA_SAUDE_PORTA` vazia impediu a subida).
  Dê um valor ou não crie a variável.

## Carga incremental e camadas (IN1–IN4)
- **Incremental**: por tabela, lê só as linhas com `campo incremental >= marca d'água` (maior data já gravada na bronze
  − `CARGA_INCREMENTAL_MARGEM_H`). Tabela sem campo incremental na política, ou sem histórico, é lida por inteiro.
  Não verifica de novo a unicidade da chave nem atualiza checkpoints (isso é da completa). Exclusões na origem só
  aparecem numa completa manual (ADMIN) enquanto a conferência leve por PK/hash (IN5/IN7) não entra.
  `Divida_Conta_Corrente` é a exceção: a incremental diária não segue essa marca. Ver a seção seguinte.
- **Saúde**: `Unidades`, `Aux_Vacina` e `Aux_Especialidades` não têm coluna de data e são relidas inteiras em toda
  incremental (dimensões pequenas; hash evita gravar o que não mudou).
- **SIL**: a API não tem data; toda execução lê tudo e a bronze só grava a linha cujo hash mudou (exceção ao IN2).
- **Educação** (`POST /api/educacao/conector/incremental`, e é o que a agenda roda): cada fonte com `*_dataAlteracao`
  lê só `>= marca d'água − CARGA_INCREMENTAL_MARGEM_H`; a marca fica em `controle.checkpoints_carga.marca_dagua`
  (0027) e **não é zerada** no fim do ciclo (só o keyset volta ao início). Sem marca, parte da maior data já gravada
  na bronze. `PES_PessoaEndereco` também entra quando `END_Endereco.end_dataAlteracao` mudou; pessoas do CoreSSO
  entram também quando o aluno/responsável ligado a elas mudou (entrada no escopo). `ACA_TipoResponsavelAluno`
  (8 linhas, sem data lida) é relida inteira. Sem linha nova ou alterada: "Concluída · nenhuma linha nova" e a
  prata/ouro não são refeitas. O log de cada fonte traz "incremental desde <data>; N lidas, X novas, Y alteradas".
  A completa (`/completa`) segue só manual, por ADMIN. Na agenda a educação roda **sempre incremental**, mesmo com
  `AGENDA_COMPLETA_DIAS` > 0 (essa variável não vale para a educação).
- **Parcial (teto de lotes)**: uma carga que para no teto de lotes (`CARGA_MAX_LOTES`/`GE_MAX_LOTES`) fica "Parcial" e
  continua do checkpoint na noite seguinte. Parcial não conta como completa (sem `ultima_completa_em`), então uma
  primeira carga de N lotes leva **~N noites** até a agenda passar para incremental. Quando a mesma agenda termina
  parcial em duas execuções seguidas, o log traz `WARNING agenda_parcial_repetida conector=<x>` e sai o alerta por
  e-mail (só com `SMTP_HOST` e `ALERTA_PARA`). Se repetir muitas noites: subir o teto de lotes ou rodar manualmente.
- **Prata e ouro só quando algo mudou**: antes de reconstruir, compara a assinatura das entradas (bronze: total, maior
  id e quarentena; confirmações de óbito; parâmetros da correlação; hash do código das regras) com a da última
  reconstrução bem-sucedida (`controle.camadas_estado`). Igual = reconstrução pulada ("Nada mudou nas entradas da prata
  e do ouro"). A reconciliação da carga completa roda do mesmo jeito. "Retomar prata e ouro" sempre reconstrói.
- Um deploy que muda as regras (correlação, mapeamentos, ouro) muda o hash e força a próxima reconstrução.

## Dívida — conta corrente (janela diária e backfill)

A `dbo.Divida_Conta_Corrente` tem dezenas de milhões de linhas. A incremental antiga usava
`max(bronze.atualizado_origem_em) − CARGA_INCREMENTAL_MARGEM_H`. Com a bronze vazia (ou parada em 2020),
isso relia o arquivo desde 1995, passava de 20 h, a agenda ficava `demorada` e uma queda `20047` marcava `falha`.
A tabela `Divida` (campo `DT_CALCULO`) não entra nesta regra.

- **Incremental diária** (agenda `divida`, sempre incremental, mesmo na primeira vez e com `AGENDA_COMPLETA_DIAS` > 0):
  lê só `Data_Movimentacao >=` meia-noite no fuso `AGENDA_FUSO` de hoje menos `DIVIDA_CC_JANELA_DIAS` (padrão 7;
  vazio, não numérico ou fora de 1..366 volta para 7 e o backend sobe). Nunca lê além da janela, mesmo com a bronze
  vazia ou antiga. Se ainda há lacuna antes da janela, o log da execução traz um `WARN` (“não relê o histórico” /
  “encaminhada à carga histórica”) e o checkpoint ganha `backfill.encaminhada_em`. A leitura da janela segue.
- **Carga histórica** (modo `historica`): uma fatia por execução, o mês de `Data_Movimentacao` ou o que vier antes,
  `DIVIDA_CC_HISTORICA_TETO_H` (padrão 4, faixa 1..12) ou `DIVIDA_CC_HISTORICA_MAX_LINHAS` (padrão 500000, faixa
  1..5000000). Não entra na janela da incremental (o teto da página é exclusivo). O cursor (data + chave do keyset v2)
  fica em `controle.checkpoints_carga.backfill` e em `ultima_chave`. Nada é zerado e não há `DELETE` na bronze.
  O ponto de partida é o mais adiantado entre esse cursor e o maior keyset já gravado na bronze *antes* da janela
  (em produção, perto de 2020-08). Mês vazio avança na mesma execução, dentro do teto de horas. Mês com linha para
  a execução em `parcial`; a próxima continua do checkpoint. `DIVIDA_CC_HISTORICA_HABILITADA=false` (também `0`,
  `nao`, `não`, `no`, `off`) desliga a fatia noturna.
- **Agenda**: a incremental roda primeiro e o status do agendamento é o dela (`sucesso`, não `demorada`).
  Se ainda há lacuna, a histórica começa na mesma noite, com o teto de horas, e **não** muda o status da agenda.
  Se a incremental do dia seguinte encontrar a histórica ainda `em_andamento`, grava `controle.parametros`
  (`divida_cc_ceder`) e a histórica para no lote seguinte como `parcial`, soltando a trava. A agenda não espera 20 h.
  `POST /api/conectores/divida/completa` continua sendo a leitura inteira (keyset, sem a janela) e não deve ser usada
  enquanto o backfill estiver aberto. Para uma fatia manual: `POST /api/conectores/divida/historica` (admin, 202).
  Retomar é iniciar de novo: o checkpoint é da tabela, não da execução.
- **Queda 20047** no meio da leitura da conta corrente (incremental ou histórica): a mesma página é tentada de novo,
  com a conexão reaberta, no máximo 3 vezes. No log: “tentativa i de 3”. Esgotadas, a execução fica `pausada`
  (`pausa_motivo=queda_origem_20047`), não `falha`. O que já entrou permanece. Outro erro continua `falha`.
- **Prata e ouro** (~3 h, globais) **não** rodam em fatia parcial. Rodam uma vez na execução histórica que alcança
  a janela (se a assinatura da bronze não mudou, a reconstrução é pulada). A incremental diária, que roda antes,
  reconstrói se a bronze da janela mudou. No meio do backfill, o refresh manual segue
  `POST /api/conectores/divida/completa/camadas-parcial`.
- **Acompanhar**: Monitor de cargas. A histórica mostra tipo “Carga histórica” e status `parcial` enquanto o buraco
  existir; `sucesso` quando `backfill.concluido` fica verdadeiro. O `WARN` da incremental confirma que a lacuna foi
  encaminhada. Não há `COUNT(*)` na origem desta tabela (a PK vem do catálogo; a agenda recebe assinatura
  indisponível e não pula a dívida por isso).

## Tributário (onda 2, TR1–TR8)
- Conectores `iptu` (Cadastro, Cadastro_Possuidor), `divida` (Divida) e `financeiro` (Financeiro_Exercicio, com recorte
  de exercício). Mesma rotina das outras bases: amostra com sucesso → carga completa → agenda.
- São **fatos**: não entram na correlação de pessoas e nunca criam cidadão. A prata tributária (`silver.imoveis`,
  `imovel_possuidores`, `lancamentos`, `dividas`) liga o fato ao cidadão só pelo CPF já correlacionado; o lançamento e a
  dívida vão para o possuidor principal ativo do imóvel. PJ e CPF sem cidadão ficam só com o documento.
- Ficha: `GET /api/gold/cidadaos/{id}/tributario` (todos os perfis autenticados, auditado como `consulta_tributario`).

## Saúde (fatos), linha do tempo e ouro agregado (onda 3, SA-F1..SA-F6)
- Saúde passa a trazer, **sem conteúdo clínico**, `Consultas` (12 meses), `Agendamento_Consulta` (12 meses), `Vacina`
  (24 meses) e as dimensões `Unidades`, `Aux_Vacina`, `Aux_Especialidades`. Queixa, HMA, suspeita, exame físico, sinais
  vitais, lote e observações estão na lista de colunas proibidas.
- São fatos: não passam pela correlação de pessoas; ligam ao cidadão pela matrícula do paciente já correlacionada.
  ❓ confirmar com a Saúde que `Consultas.Cod_Paciente` e `Agendamento_Consulta.Cod_Pac` são a `Matricula`.
- Linha do tempo: `silver.eventos` (consulta, agendamento, vacina, posse de imóvel, pagamento, parcela vencida,
  inscrição em dívida). API `GET /api/gold/cidadaos/{id}/linha-do-tempo?limite=&antes=AAAA-MM-DD` (auditada).
- Saúde do cidadão: `GET /api/gold/cidadaos/{id}/saude` (próximos agendamentos, atendimentos, vacinas; auditada).
- Ouro agregado: `gold.indicadores` (série, período, dimensão, valor; sem pessoa; grupos de saúde com menos de 5 casos
  suprimidos). API `GET /api/indicadores?series=kpi,saude_atend_mes,...` para os painéis.

## Explorador de vínculos (onda 6, VN1–VN5)
- Tela **Dados → Explorador de vínculos** (só `admin` e `admin_lgpd`): parte de uma pessoa e abre, um nível por clique,
  imóveis → outros possuidores (pessoas e empresas) → os imóveis deles, até 3 níveis.
- `GET /api/vinculos/{no}?motivo=&processo=&nivel=`: motivo obrigatório (mínimo `REVELAR_MOTIVO_MIN`); ids opacos
  (`pf:` cidadão, `im:` imóvel, `ps:` possuidor sem cidadão) — CPF/CNPJ nunca vão na URL e saem mascarados; cada
  abertura auditada como `consulta_vinculos` (alvo = cidadão quando é pessoa).
- Sócios de empresas (ISS) e família (Senior/CadÚnico) entram como novos tipos de vínculo quando esses conectores forem ligados.

## Políticas de dados e retenção (onda 7, PL1–PL4)
- Tela **Dados → Políticas de dados**: regras gerais, conjuntos (classificação, base legal, retenção, tratamento, quem vê),
  matriz perfis × áreas e a limpeza automática. Configuração versionada em `app/catalogo/politicas_dados.py` (muda por PR).
- Retenção (`app/services/retencao.py`): uma vez por dia, depois das cargas da agenda (ou **Executar agora**, admin,
  auditado). Apaga só **versões antigas** da bronze (com versão mais nova e extraídas há mais de
  `RETENCAO_BRONZE_VERSOES_DIAS`, padrão 7) e logs técnicos com mais de `RETENCAO_LOGS_DIAS` (90). Nunca apaga a versão
  atual de um registro, linha citada pela prata, quarentena nem a auditoria. Cada execução fica em `controle.execucoes`
  (tipo `retencao`).

## Cadastro físico de imóveis da SIL (CSV)

A API da SIL não traz o cadastro físico. A carga lê o CSV (latin1, separador `;`, cabeçalho na 1ª linha,
`;` sobrando no fim de cada linha) e faz upsert em `bronze.sil_imoveis_fisico` por `idfisico`
(`INSERT ... ON CONFLICT (idfisico) DO UPDATE`). Rodar de novo não duplica: linha igual é ignorada,
linha mudada é atualizada. Cada execução grava `controle.execucoes` com `sistema='SIL'`,
`tipo='carga_sil_imoveis_fisico'`, contagens (`lidos`, `novos`, `atualizados`, `ignorados`) e
`finalizado_em`, no mesmo lugar que o painel e o chat leem a SIL. A mensagem e o log só têm contagens
(CPF/CNPJ não entra neles). A tabela nasce na migração `0047` no boot do backend (`alembic upgrade head`);
não usa `SEED_ON_BOOT` e não apaga outras tabelas. O `scripts/reset_sil.py` não mexe nesta tabela.

O `docker-compose.yml` não monta pasta de arquivo no backend (o volume `srvdisk` é só a medição de disco,
somente leitura) e não há tela de upload deste CSV. O caminho simples é o stdin: o arquivo fica na máquina
de quem opera e não é gravado no container.

Na pasta do compose, no servidor:

```bash
docker compose exec -T backend python -m scripts.carga_sil_imoveis --arquivo - --usuario "Nome do operador" < /caminho/no/host/sil.csv
```

## Reset da SIL (recomeçar do zero) — `backend/scripts/reset_sil.py`

Pedido do Leandro em 29/10/2026. Só o DevOps roda, e só depois do OK do Leandro no privado. O script **não chama a
API SIL** e não toca em Saúde, educação, SEI nem nas outras fontes. A `controle.auditoria` nunca é apagada: o reset
grava nela uma linha `acao='reset_sil'` (operador, modo, contagens por tabela antes/depois e o schema de backup).

**Escopo (exatamente estas tabelas e filtros):**

| Tabela | Linhas | Ação |
|---|---|---|
| `bronze.registros` | `upper(sistema_origem)='SIL'` (inclui quarentena e as linhas `sandbox`) | apaga |
| `silver.empresas_sil` | todas (prata exclusiva da SIL) | apaga |
| `silver.vinculos`, `silver.correlacoes_pendentes`, `silver.inconsistencias` | `upper(sistema)='SIL'` (a SIL é "fato"; esperado 0) | apaga |
| `gold.cidadao_dados` | `upper(sistema)='SIL'` de cidadãos que não são "só SIL" | apaga |
| `controle.logs` | das execuções da SIL | apaga |
| `controle.checkpoints_carga` | `lower(sistema)='sil'`, produção e o antigo `sandbox` | apaga (a próxima carga recria com `posicao=0`, ou seja, `Sequencia=1`) |
| `gold.cidadao_sistemas` | cidadãos que ficam no ouro e têm `"SIL"` na lista (menos o "só SIL" mantido sem a flag) | recalcula `sistemas`: a lista anterior sem `"SIL"` mais as fontes dos dados que ficam em `gold.cidadao_dados` (ordenada). Quem tem dado de outra fonte nunca fica com `[]` (ex.: `["SIL"]` + óbito do cemitério vira `["CEMITERIO"]`) |
| `controle.camadas_estado` | as que apontam para uma execução da SIL | atualiza `execucao_id=NULL` |
| `controle.agendamentos` | `conector='sil'` | volta ao estado inicial, **`ativo=false`** (horário mantido) |
| `controle.execucoes` | `lower(sistema)='sil'` | apaga |
| `gold.cidadao_dados` + `gold.cidadao_sistemas` | **só com `--remover-ouro-so-sil`**: cidadão cuja única fonte é a SIL (`sistemas=["SIL"]` e nenhum dado do ouro de outra fonte) | apaga |

Fica de fora: API SIL, outras fontes, `controle.auditoria`, `silver.cidadaos`. Sem a flag, o cidadão "só SIL"
continua no ouro com `sistemas=["SIL"]` até a próxima reconstrução do ouro.

**Proteções:** uma transação só. Logo depois do BEGIN pega `pg_try_advisory_xact_lock` na mesma chave das cargas da
SIL (`crc32('amostra:SIL')`, a de `app.services.trava.chave_lock`, da carga completa e da `amostra_sil`): se uma carga
estiver rodando, recusa (saída 2) sem mudar nada; e nenhuma carga SIL começa enquanto o reset não termina. Ligar a
agenda da SIL (`PUT /api/agenda/sil` com `ativo=true`) tenta a mesma trava antes de gravar: ocupada (carga ou reset
em andamento) → 409 com mensagem fixa, `ativo` continua `false` e a recusa vai para a auditoria
(`agenda_alterada_recusada`, `motivo=sil_trava_ocupada`). Desligar ou mudar o horário não depende da trava. A
conferência da auditoria é "nenhuma linha anterior sumiu" (outras sessões podem auditar em paralelo). Recusa
também (saída 2) se a agenda da SIL estiver `ativo=true`, se houver execução SIL
`em_andamento`, se faltar `--usuario` ou se o schema de backup já existir com tabelas. Confere que nada da SIL sobrou
e que as contagens das outras fontes (e da auditoria) não mudaram; qualquer divergência dá ROLLBACK (saída 3). A
saída mostra só contagens.

**Backup (dentro da mesma transação, antes de apagar):** as linhas que vão sair/mudar são copiadas para o schema
`backup_sil_20261029` (`--schema-backup` troca o nome), uma tabela por alvo (`bronze__registros`,
`controle__execucoes`, ...). Cada cópia tem de bater com a contagem da origem, senão ROLLBACK. O schema fica com
`REVOKE ALL` de `PUBLIC` e de todos os outros papéis; só o dono (o `POSTGRES_USER`, único papel que o app usa) lê.
A simulação desfaz também o schema de backup. As cópias do ouro "só SIL" (`gold__cidadao_dados__so_sil`,
`gold__cidadao_sistemas__so_sil`) existem sempre (vazias sem a flag), e `gold__cidadao_sistemas__tira_sil` guarda a
lista de sistemas anterior. Depois do COMMIT o script relê `controle.agendamentos.ativo` e mostra o valor. Opcionalmente, antes de tudo, um dump extra fora do banco:

```bash
docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -Fc -t bronze.registros -t silver.empresas_sil \
  -t silver.vinculos -t silver.correlacoes_pendentes -t silver.inconsistencias -t gold.cidadao_dados \
  -t gold.cidadao_sistemas -t controle.logs -t controle.checkpoints_carga -t controle.camadas_estado \
  -t controle.agendamentos -t controle.execucoes "$POSTGRES_DB"' > backups/pre-reset-sil-$(date +%F).dump
```

**Rodar:**

```bash
docker compose exec backend python -m scripts.reset_sil --usuario "Nome do operador"              # simulação (ROLLBACK)
docker compose exec backend python -m scripts.reset_sil --usuario "Nome do operador" --confirmar  # aplica
# com a decisão do Leandro de tirar do ouro quem só existe pela SIL: acrescente --remover-ouro-so-sil
```

**Rollback** (devolve as linhas e o checkpoint/agenda anteriores; usa a mesma flag do reset):

```bash
docker compose exec backend python -m scripts.reset_sil --imprimir-rollback > rollback-sil.sql
docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v operador="Nome"' < rollback-sil.sql
```

O SQL é `INSERT INTO <tabela> SELECT * FROM backup_sil_20261029.<cópia>` (execuções primeiro, por causa das FKs),
sempre incluindo todo o ouro que está no backup (com ou sem a flag no reset), depois `UPDATE` da agenda, da
`gold.cidadao_sistemas` (volta o `"SIL"`) e da `camadas_estado` com os valores do backup, e uma linha `reset_sil_rollback` na
auditoria, tudo com `ON_ERROR_STOP` numa transação. Só faz sentido antes de uma nova carga da SIL (senão há conflito
de chave e o psql para sem mudar nada).

**Limpeza do backup:** o script nunca apaga o schema de backup. Remover só manualmente, **com OK explícito do
Leandro e no mínimo 7 dias depois do reset**: conferir a primeira carga nova, registrar na auditoria e então
`DROP SCHEMA backup_sil_20261029 CASCADE;`.

## Educação: documentos (PES_PessoaDocumento) e releitura de uma fonte só

**Tipos de documento.** A carga lê primeiro o catálogo `FRA_CoreSSO.dbo.SYS_TipoDocumentacao`, que tem 7 linhas e
nenhum dado pessoal. Um tipo é aceito quando `tdo_classificacao` está em (1, 3, 4), que são CPF, PIS e NIS, ou quando a
sigla é `CPF`, `NIS`, `PIS` ou `PIS/PASEP`. A sigla é comparada sem diferenciar maiúsculas e sem os espaços das pontas. Qualquer
outra classificação é ignorada: na origem, os 7 tipos estão com 99. CNS (saúde, fora da v1), CIN, CNPJ, RG e sigla vazia ficam de fora.
Os `tdo_id` aceitos entram como **parâmetros** em `d.tdo_id IN (...)`, e cada linha recebe a classe derivada em
`tdo_classe`. Se o catálogo não tiver nenhum tipo aceito, a carga (e a amostra) termina em `falha` com o código
`sem_tipo_documento` e uma mensagem fixa, sem o texto da exceção. CPF e NIS/PIS vão para a prata da educação.

**Tabela vazia (todas as fontes).** Quando uma tabela termina a carga **completa** com 0 linhas lidas, a execução
continua `sucesso` (a agenda, a assinatura e a `ultima_completa_em` não mudam), mas:
- grava um log `WARN`/`WARNING` com `[tabela_vazia]` e o nome da tabela;
- recebe o código `tabela_vazia` (`erro_classe`) e as tabelas (`erro_tabela`);
- leva o aviso "Atenção: N tabela(s) terminaram a carga completa com 0 linhas lidas (...)" na mensagem;
- mostra o campo `alerta` na API do card (`GET /api/conectores/{c}/completa`), na última execução e na agenda;
- dispara e-mail pela agenda quando `SMTP_HOST` e `ALERTA_PARA` estão configurados.

Vale para Saúde, Cemitério, IPTU, Dívida, Financeiro, SIL e educação. Na carga incremental, 0 linhas é normal e não
gera aviso.

**Reler só PES_PessoaDocumento, sem carga completa.** Esse procedimento não apaga nada da bronze.
1. Confira que não há carga completa da educação em andamento. Se houver, o script recusa com saída 2.
2. Dentro do container do backend:
   `python -m scripts.releitura_fonte_educacao --fonte PES_PessoaDocumento --usuario "Nome do operador"`
   O script só altera `controle.checkpoints_carga`:
   - a fonte volta ao início (posição 0, não concluída);
   - os checkpoints das outras 12 tabelas passam a `concluída`, com a posição igual à contagem de linhas que cada
     uma já tem na bronze. É assim que a carga pula essas 12 e lê só a fonte pedida;
   - o pedido é auditado (`educacao_releitura_fonte`).
3. Rode a carga completa da educação pela tela, pela agenda ou pelo "Executar agora". A janela noturna continua
   valendo. Ela lê **só** PES_PessoaDocumento e, ao fechar o ciclo, reconstrói a prata da educação a partir da bronze
   inteira, sem reler as outras 12 tabelas.
4. Confira no card que a execução ficou `sucesso`, sem o alerta `tabela_vazia`, e com as linhas lidas da tabela.
O mesmo vale para qualquer outra fonte da educação (`--fonte <nome>`).

**Releitura no deploy, sem terminal (`SIGPMF_RELEITURA_FONTE`).** Para quando não há terminal no container. É de uso
único e não fica no Dockerfile: é uma variável de ambiente que você define no Coolify só para um deploy.
1. Antes, **desligue a agenda da educação** (senão a releitura recusa com `agenda_ligada`) e confira que já existe uma
   amostra da educação com `sucesso`.
2. Defina `SIGPMF_RELEITURA_FONTE=PES_PessoaDocumento` (ou outra fonte do catálogo da educação) e faça o deploy no
   SHA aprovado. **Marcador = fonte + SHA do deploy.** O SHA vem de `SOURCE_COMMIT` (o Coolify injeta; o
   `docker-compose.yml` declara no serviço backend; vazio = ausente), com fallback para `GIT_SHA` e depois `SIGPMF_BUILD_SHA` (só hex de 7 a 40
   caracteres). Sem SHA válido, recusa com `sem_sha_deploy` (não lê nada) em vez de arriscar repetir.
3. O boot não espera: a app sobe e o `/health` responde normalmente. Uma thread em segundo plano espera o `/health`
   da própria app dar 200 em `http://127.0.0.1:<SIGPMF_RELEITURA_SAUDE_PORTA>/health` (porta padrão **8000**; se o
   backend escutar em outra porta, ajuste a variável, senão recusa `sem_saude`), até `SIGPMF_RELEITURA_SAUDE_MAX_S`
   (padrão 600 s; senão recusa `sem_saude`), e então:
   - pega a **mesma trava** da carga da educação (advisory lock do sistema) e a segura até o fim;
   - já com a trava, **confere o marcador de novo**: se outra instância no mesmo SHA já concluiu, não relê
     (log `INFO [releitura_deploy:ja_executada]`). Assim duas instâncias subindo com o mesmo SHA não rodam duas vezes;
   - roda a mesma lógica de `scripts.releitura_fonte_educacao` com o usuário `sistema-deploy` (auditado em
     `educacao_releitura_fonte`) e lê só essa fonte. A janela noturna continua valendo (`SIGPMF_EDUCACAO_JANELA_NOTURNA`);
   - ao fechar o ciclo, reprocessa a prata da educação e o vínculo com o cidadão (ouro), como a carga completa;
   - grava a auditoria `educacao_releitura_deploy` e o marcador `concluida` em `controle.acoes_unicas` (fonte + SHA).
4. Recusas, sempre com código fixo e sem texto de exceção: `fonte_desconhecida` (não lê nada), `agenda_ligada`,
   `sem_amostra`, `fora_janela`, `trava_ocupada`, `em_andamento`, `sem_credencial`, `sem_saude`, `sem_sha_deploy`. Cada uma grava log
   `WARNING [releitura_deploy:<codigo>]`, a auditoria `educacao_releitura_deploy_recusada` e uma execução
   `releitura_deploy` com status `recusada` e campo `alerta` (código e texto) na última execução do painel.
   **Atenção (`fora_janela`):** a janela noturna da educação vale também aqui. Um deploy **de dia** com
   `SIGPMF_EDUCACAO_JANELA_NOTURNA` ligada recusa com `fora_janela` (nada é lido). Para reler de dia, desligue a janela
   antes do deploy ou faça o deploy dentro da janela; o próximo boot no mesmo SHA tenta de novo.
5. Acompanhe em `GET /api/educacao/releitura-deploy` (ADMIN): fonte, SHA (`token`), status (`concluida`, `falha`, `recusada`,
   `em_andamento`), código e execução.
6. **Repetição.** Reiniciar no mesmo SHA não relê (log `INFO [releitura_deploy:ja_executada]`). Falha, recusa ou
   queda no meio **não** marcam `concluida`: o próximo boot no mesmo SHA tenta de novo. Um deploy de SHA novo com a
   variável ainda definida relê de novo — por isso remova a variável logo depois.
7. **Depois de `concluida`, remova `SIGPMF_RELEITURA_FONTE` do Coolify** e religue a agenda
   da educação, se for o caso. Sem a variável, o boot não faz nada.

## Acesso por secretaria (PR-06, `SIGPMF_RBAC_SECRETARIA`)

- Tela de TI: menu **TI → Acesso por secretaria** (`/ti/acesso-secretaria`), só perfil `admin`. Busca por nome ou e-mail
  (o termo e o id do usuário vão só no corpo de POST, nunca na URL nem no log), vigência, quem cadastrou, remoção com
  motivo (lógica, nunca DELETE) e histórico vindo de `controle.auditoria`. Prefeito = vínculo "Todas as secretarias".
- Regra nas consultas nominais (ficha, saúde, impostos, educação, linha do tempo, listas de cidadãos): só com
  `SIGPMF_RBAC_SECRETARIA=true`. Desligada (padrão) = comportamento de antes. **Ordem para ligar em produção:**
  1) deploy com a variável ausente; 2) TI cadastra os vínculos de todos os usuários (inclusive o do prefeito);
  3) só então `SIGPMF_RBAC_SECRETARIA=true` e redeploy. Ligar antes corta o acesso de quem ainda não tem vínculo (403).
- Com a regra ligada, toda consulta liberada grava `controle.auditoria_acesso` (somente inserção) e toda recusa grava
  `acesso_secretaria_negado` em `controle.auditoria` (sem PII). Vínculo vencido, futuro ou removido = 403 na hora.
- Secretarias e mapa domínio → secretaria ficam nas tabelas `controle.secretarias` e `controle.dominio_secretaria`
  (seed na 0033: EDUCACAO, SAUDE, FAZENDA, ASSISTENCIA_SOCIAL, ADMINISTRACAO, SERVICOS_URBANOS, TODAS; saúde → SAUDE,
  tributário/impostos → FAZENDA, educação → EDUCACAO, **cemitério → SERVICOS_URBANOS com `a_confirmar=true`**).
  A TI (admin) ajusta sem deploy por `POST /api/ti/acesso-secretaria/referencia/secretaria|dominio` (upsert auditado,
  sem DELETE; desativar = `ativo=false`). Vínculo novo só aceita secretaria ativa da tabela. Domínio sem dono = qualquer
  vínculo vigente.
- Com vínculo vigente o dado nominal sai **sem máscara, inclusive o CPF completo** (TL 29/10), e a linha de
  `controle.auditoria_acesso` marca `revelou_cpf`. Admin sem vínculo recebe 403 (confirmado).
- **Menores só para a Educação; dado clínico (rota da Saúde) só para a Saúde** (prefeito vê tudo, com auditoria).
- A regra libera só pela secretaria **DONA** do domínio: vínculo com secretaria que não é dona de nenhum domínio do
  cidadão = 403 (ficha, linha do tempo, /sistemas, acessos); listas e CSV mostram só cidadãos com domínio da dona e
  escondem menores para quem não é Educação. Domínios do seed além dos da ficha (decisão do TL 29/10):
  `qualidade_dados` (pendências, inconsistências, confirmar óbito) e `explorador` → TODAS (prefeito); `sei` →
  ADMINISTRACAO; cemitério → SERVICOS_URBANOS segue `a_confirmar`. Admin sem vínculo perde esses três.
- **admin_lgpd por função** nesses três (pendências/inconsistências, explorador, confirmar óbito), sem vínculo: motivo
  obrigatório no cabeçalho `X-SIGPMF-Motivo` (mínimo de 10 caracteres; nunca na URL). Sem motivo = 400 e tentativa
  auditada (`acesso_por_funcao_negado`); com motivo = `acesso_por_funcao` (com o motivo) + linha em
  `controle.auditoria_acesso` (secretaria `FUNCAO_ADMIN_LGPD`). Só vale com a regra ligada.
- Vínculos (QA #50 c2): ninguém concede vínculo a si mesmo (403, auditado, qualquer secretaria). `adicionar` recusa TODAS
  (422, auditado). O TODAS só sai por `POST /api/ti/acesso-secretaria/vinculos/conceder-prefeito`, exclusivo do
  `admin_lgpd`, com motivo e sem data de fim. Recusas auditadas: conceder a si mesmo, a conta de perfil admin/admin_lgpd,
  ou a quem já concedeu TODAS ao solicitante (concessão cruzada). A linha TODAS da referência não muda e nenhum domínio
  é apontado para TODAS pela API (só o seed). `/contagens/{eid}/cpfs-repetidos` (PR-07): admin_lgpd com motivo no
  cabeçalho quando a regra está ligada.
- `/gold/cidadaos/{cid}/sistemas` (e `sistemas` na ficha) sai **vazio para quem não é prefeito** até existir o mapa
  sistema → domínio.
- **Pós-MVP:** telas para ajustar `controle.secretarias`/`controle.dominio_secretaria` e para a remoção do vínculo
  TODAS (hoje só pela API, admin e admin_lgpd respectivamente). Antes de ligar a regra, as telas do explorador e de
  pendências precisam enviar `X-SIGPMF-Motivo` para o admin_lgpd.
  O teste `test_qa2_toda_rota_do_app_esta_classificada` falha se surgir rota nova sem classificação.
- `admin_lgpd` revela CPF, aluno e empresa **por função, sem vínculo**, sempre com motivo e auditoria (sem motivo =
  400 + `revelar_cpf_negado`). O vínculo TODAS não é editado nem encerrado por `editar`/`remover` (422).
- Vínculo do prefeito (TODAS): não sai pela tela de TI; só o perfil `admin_lgpd` remove, por
  `POST /api/ti/acesso-secretaria/vinculos/remover-prefeito`, com motivo (10+ caracteres), auditado.

## Bancos permitidos da origem SQL Server (R1/R2 do #49)
- `autoriza_base` aceita só os bancos de `BASES_PERMITIDAS` (`app/connectors/sqlserver/politicas.py`): Saude,
  Cemiterio, ISS, IPTU, Divida, Financeiro, API SIL, DBSENIOR, FRA_GestaoEscolar, FRA_CoreSSO e Correios. O nome é normalizado
  (NFKC, sem caracteres invisíveis, sem colchetes/aspas/`;`/espaços nas pontas, casefold); nome com qualquer decoração
  além de um par de colchetes é recusado (`base_nome_invalido`), banco de descarte/Internet dá `base_descartada` e o
  resto `base_fora_da_lista`. Banco novo entra só por PR. **Antes do deploy**, conferir que todo
  `SQLSERVER_DATABASE*`, `SIGPMF_SRC_GESTAOESCOLAR_DB` e `SIGPMF_SRC_CORESSO_DB` configurado está na lista.
- Todo leitor novo abre conexão por `app/connectors/sqlserver/guardas.conecta_guardado` (o LeitorGE já usa; o job de
  contagens do #51 vai usar). `garante_sem_escrita(conn)` usa `fn_my_permissions` (permissões efetivas, inclusive
  herdadas de papel, `public` e papel customizado) e recusa credencial com INSERT/UPDATE/DELETE/ALTER/CONTROL etc.
- Contagens (#51): toda base passa por `autoriza_base` antes de conectar. Consulta com banco fora da lista fica
  `desligada` (código `base_fora_da_lista`/`base_descartada`, log INFO, sem conexão, não conta como falha) até o banco
  entrar na lista por PR. Depois do login mínimo, `fn_my_permissions` recusa a base com `login_com_escrita` se o
  login tiver QUALQUER permissão efetiva de escrita.
- Correção do TL (R1/R2): o nome do banco é comparado depois do NFKC (ligadura/largura total casam: `ﬁnanceiro` =
  Financeiro) e a conexão usa SEMPRE o nome canônico da lista, nunca o valor bruto da configuração. Nas contagens,
  bancos citados no SQL (`X.dbo.`, `[X].[dbo].`, `"X".dbo.`, `X..T`, `X.outro_schema.T`) também passam pela lista:
  fora dela a consulta fica `desligada` sem conectar. OPENQUERY/OPENROWSET/OPENDATASOURCE e nomes de 4 partes:
  sempre `falha` com `acesso_remoto_recusado`. Q5 (Central) e Q6 (cita Simples_Nacional) continuam de fora:
  `ajustar` segue verdadeiro e só entram com `CONTAGENS_ATIVAS`. Q-A5 (Central) e Q9 (CadastroUnico) são
  selecionadas, mas ficam `desligada` sem conectar (`base_fora_da_lista`). A Q10 (DBSENIOR) roda: desde o PR 98
  o banco está em `BASES_PERMITIDAS` e `ajustar` continua falso.

## Dependências Python (lock)
- `backend/requirements.in` lista só as dependências diretas (as mesmas versões que já rodavam em produção, com `opentelemetry-api==1.45.3`). `backend/requirements.txt` é o **lock completo** (todas as transitivas fixadas) e é o que o Dockerfile e o CI instalam (`pip install --no-deps -r ... && pip check`). `requirements-dev.in/.txt` acrescenta pytest e ruff, limitado pelo lock de runtime.
- O lock foi gerado com `uv 0.13.8` e `--exclude-newer 2026-12-04T15:50:00-03:00` (instante do deploy do #123): as versões coincidem uma a uma com o ambiente que o Tester instalou do mesmo pin. Sem upgrade oportunista.
- Regerar (só quando alguém decidir subir uma versão; o CI compara o lock com o que o `uv` gera dos `.in`):
  `cd backend && uv pip compile requirements.in --python-version 3.12 --exclude-newer <data> -o requirements.txt` e
  `uv pip compile requirements-dev.in -c requirements.txt --python-version 3.12 --exclude-newer <data> -o requirements-dev.txt`
  (use a mesma `<data>` nos dois e no passo "Lock reproduzível" do CI).
- O job `pip-audit` do CI roda `pip-audit --no-deps --disable-pip` nos dois locks. Se uma CVE nova aparecer, o job fica vermelho: documente aqui e decida o upgrade com o Tech Lead; não suba versão sem avisar. CVEs conhecidas hoje: nenhuma (04/12/2026).

## Proxy, cookie Secure, HSTS e CSP
- O Coolify/Traefik termina o TLS e o nginx do frontend repassa o esquema original ao backend: `X-Forwarded-Proto` vale só se for `http` ou `https`; ausente ou outro valor cai no `$scheme` da conexão (map `$sigpmf_proto` em `frontend/nginx.conf`).
- O backend sobe com `uvicorn --proxy-headers` e só confia em `X-Forwarded-*` de `FORWARDED_ALLOW_IPS`, que o compose define como loopback + faixas privadas (o backend não publica porta, então o único peer é o nginx na rede interna). Com isso o cookie `franca_cidadao` ganha `Secure` quando a conexão original é HTTPS e `request.client.host` passa a ser o IP real do cliente (antes era o IP do nginx para todos): o limite por IP do portal e o do login agora separam clientes de verdade.
- HSTS (`max-age=86400`, 1 dia, sem `includeSubDomains`/`preload`, porque o domínio é compartilhado) só sai quando o esquema original é HTTPS. É uma rampa: depois de confirmar que não resta HTTP no domínio, subir para `max-age=31536000` em `frontend/nginx.conf` (map `$sigpmf_hsts`). CSP em `frontend/security-csp.conf`, só nas páginas do SPA (`/` e `/assets/`): `default-src 'self'`, `script-src 'self'`, `style-src 'self' 'unsafe-inline'` (o React usa `style=""`), `img-src`/`font-src` com `data:`, `connect-src 'self'`, `object-src 'none'`, `frame-ancestors 'none'`.
- Validação: `scripts/check_csp_dist.py` no CI (sem script inline, eval nem recurso externo no build); curl dos cabeçalhos no job docker do CI; em 04/12/2026, Chrome headless nas 25 rotas do SPA com a CSP em modo bloqueio e a API simulada: 0 violações. Dados reais podem exercitar telas não cobertas: se aparecer bloqueio, o console mostra `violates the following Content Security Policy`. Para só observar, troque o nome do cabeçalho em `security-csp.conf` por `Content-Security-Policy-Report-Only` e reimplante o frontend.

## Limite de falhas no login
`POST /api/auth/login` reserva a vaga **antes** de validar a senha (insert + `SELECT … FOR UPDATE` na mesma transação, uma linha por usuário e, se couber, por IP). Assim uma rajada paralela não ultrapassa o teto. Só falha de credencial permanece no contador: no sucesso a vaga do usuário é zerada e a do IP, se houver, é desfeita. Teto: 5 por usuário e 20 por IP, janela de 15 min (`LOGIN_MAX_FALHAS_*` / `LOGIN_JANELA_MIN`). Persistido em `controle.portal_acessos` (tipo `limite_login`, sem migração). A chave é um HMAC do identificador **inteiro** (sem truncar em 200 caracteres); nada fica em claro. No teto responde `429` com `Retry-After` (segundos) mesmo para a senha certa. A auditoria grava `login_falha` a cada erro e `login_bloqueado` uma vez por bloqueio (`por: usuario|ip`). O bloqueio por usuário vale de qualquer origem: quem errar a senha de um colega pode travar a conta dele por até 15 min.
O limite por IP **só vale quando o `request.client.host` é um IP público**. Se o endereço visto for de proxy ou estiver nas faixas de `FORWARDED_ALLOW_IPS` (padrão: loopback e redes privadas), ou se o IP real não chegar (todo mundo aparece com o IP do nginx), o limite por IP é ignorado — vale só o do usuário — e o backend registra um WARNING uma vez no processo. Isso evita um lockout global de 15 min.


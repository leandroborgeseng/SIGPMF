#!/usr/bin/env bash
# Ensaio de restore num Postgres descartável em /tmp.
# Não fala com o B2, não usa o DATABASE_URL do app e não toca no banco do SIGPMF.
set -euo pipefail

RAIZ=$(cd "$(dirname "$0")/.." && pwd)
PYTHON="${SIGPMF_PYTHON:-python3}"
export PYTHONPATH="${RAIZ}/backend${PYTHONPATH:+:$PYTHONPATH}"

if ! "$PYTHON" -c 'import httpx, app.backup.restaurar' >/dev/null 2>&1; then
  echo "defina SIGPMF_PYTHON com um interpretador que tenha as dependências do backend" >&2
  exit 1
fi

bin_pg() {
  local nome="$1" achado
  if command -v "$nome" >/dev/null 2>&1; then
    command -v "$nome"
    return
  fi
  achado=$(ls /usr/lib/postgresql/*/bin/"$nome" 2>/dev/null | sort | tail -1 || true)
  if [[ -z "$achado" ]]; then
    echo "falta o binário ${nome} (cliente/servidor PostgreSQL 16 ou mais novo)" >&2
    exit 1
  fi
  printf '%s\n' "$achado"
}

INITDB=$(bin_pg initdb)
PG_CTL=$(bin_pg pg_ctl)
PSQL=$(bin_pg psql)
PG_DUMP=$(bin_pg pg_dump)

DIR=$(mktemp -d /tmp/sigpmf-ensaio-pg.XXXXXX)
DUMP=$(mktemp /tmp/sigpmf-ensaio-dump.XXXXXX)
PW=$(mktemp /tmp/sigpmf-ensaio-pw.XXXXXX)
INITLOG=$(mktemp /tmp/sigpmf-ensaio-initdb.XXXXXX)
PORT=$("$PYTHON" -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()')
SENHA='ensaio-so-neste-cluster'

cleanup() {
  if [[ -n "${PG_CTL:-}" && -d "${DIR:-/nonexistent}" ]]; then
    "$PG_CTL" -D "$DIR" -m immediate stop >/dev/null 2>&1 || true
  fi
  rm -rf "${DIR:-}"
  rm -f "${DUMP:-}" "${PW:-}" "${INITLOG:-}"
}
trap cleanup EXIT

falha_log() {
  local log="$1"
  echo "comando falhou; log ${log}:" >&2
  cat "$log" >&2 || true
  exit 1
}

printf '%s\n' "$SENHA" > "$PW"
chmod 600 "$PW"
# O log fica fora do diretório: o shell cria o arquivo de redirecionamento antes do initdb,
# e initdb recusa um diretório que já tenha arquivo.
if ! "$INITDB" -D "$DIR" --username=ensaio --pwfile="$PW" --auth-local=trust --auth-host=scram-sha-256 \
     --encoding=UTF8 --locale=C >"$INITLOG" 2>&1; then
  falha_log "$INITLOG"
fi
if ! "$PG_CTL" -D "$DIR" -l "$DIR/ensaio.log" -w start \
     -o "-p ${PORT} -k ${DIR} -c listen_addresses=127.0.0.1" >"$DIR/ctl.log" 2>&1; then
  falha_log "$DIR/ensaio.log"
fi

psql_exec() {
  "$PSQL" -h "$DIR" -p "$PORT" -U ensaio -d "$1" -v ON_ERROR_STOP=1 -c "$2"
}
psql_at() {
  "$PSQL" -h "$DIR" -p "$PORT" -U ensaio -d "$1" -v ON_ERROR_STOP=1 -tA -c "$2"
}

psql_exec postgres "CREATE DATABASE sigpmf_ensaio;"
psql_exec sigpmf_ensaio "CREATE TABLE ensaio (id int PRIMARY KEY, valor text NOT NULL); INSERT INTO ensaio VALUES (1, 'ZZTESTE-restore-ensaio');"

PGPASSWORD="$SENHA" "$PG_DUMP" -h 127.0.0.1 -p "$PORT" -U ensaio -d sigpmf_ensaio \
  --format=custom --no-password --file "$DUMP"
"$PYTHON" -c 'import pathlib,sys; assert pathlib.Path(sys.argv[1]).read_bytes()[:5]==b"PGDMP"' "$DUMP"

set +e
SIGPMF_RESTORE_DATABASE_URL="postgresql://ensaio:${SENHA}@127.0.0.1:${PORT}/sigpmf" \
  "$PYTHON" -m scripts.restaurar_backup --arquivo "$DUMP" >"$DIR/recusa.out" 2>"$DIR/recusa.err"
codigo=$?
set -e
if [[ "$codigo" -eq 0 ]]; then
  echo "a recusa do banco sigpmf não aconteceu" >&2
  cat "$DIR/recusa.err" >&2 || true
  exit 1
fi
if grep -F "$SENHA" "$DIR/recusa.out" "$DIR/recusa.err" >/dev/null; then
  echo "a senha apareceu na recusa" >&2
  exit 1
fi
echo "RECUSADO destino sem marcador (código ${codigo})"
test "$(psql_at sigpmf_ensaio "SELECT valor FROM ensaio;")" = "ZZTESTE-restore-ensaio"

psql_exec sigpmf_ensaio "DROP TABLE ensaio;"
set +e
SIGPMF_RESTORE_DATABASE_URL="postgresql://ensaio:${SENHA}@127.0.0.1:${PORT}/sigpmf_ensaio" \
  "$PYTHON" -m scripts.restaurar_backup --arquivo "$DUMP" >"$DIR/restore.out" 2>"$DIR/restore.err"
codigo=$?
set -e
if [[ "$codigo" -ne 0 ]]; then
  echo "restore do ensaio falhou (${codigo})" >&2
  cat "$DIR/restore.err" >&2 || true
  exit 1
fi
if grep -F "$SENHA" "$DIR/restore.out" "$DIR/restore.err" >/dev/null; then
  echo "a senha apareceu no restore" >&2
  exit 1
fi
grep -q "restore ok: banco=sigpmf_ensaio" "$DIR/restore.out"
test "$(psql_at sigpmf_ensaio "SELECT valor FROM ensaio;")" = "ZZTESTE-restore-ensaio"
echo "ENSAIO_RESTORE_OK ZZTESTE-restore-ensaio"

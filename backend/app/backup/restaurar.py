"""Restore de um dump custom num Postgres descartável.

Não lê DATABASE_URL. O nome do banco precisa terminar com _test, _ensaio, _restore ou
_descartavel. Host fora de localhost exige --permitir-host-remoto. Não apaga objeto no B2.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path

from app.backup.erros import BackupErro, RecusaRestore
from app.backup.pre_migracao import (
    Run,
    ambiente_pg,
    analisar_database_url,
    baixar,
    exigir_cliente_16,
    montar_config,
    silenciar_http_cliente,
    texto_limpo,
    validar_arquivo_custom,
)

_DESCARTAVEL = re.compile(r"(?i).*(?:_test|_ensaio|_restore|_descartavel)$")
_HOST_LOCAL = {"localhost", "127.0.0.1", "::1"}


def validar_destino(url: str, permitir_remoto: bool):
    try:
        destino = analisar_database_url(url)
    except BackupErro as exc:
        raise RecusaRestore(str(exc)) from None
    if not _DESCARTAVEL.fullmatch(destino.dbname):
        raise RecusaRestore(
            "destino recusado: o banco precisa terminar com _test, _ensaio, _restore ou _descartavel"
        )
    if not permitir_remoto and destino.host not in _HOST_LOCAL:
        raise RecusaRestore(
            "destino recusado: host fora da máquina local (use --permitir-host-remoto só num servidor descartável)"
        )
    return destino


def restaurar_arquivo(
    url: str,
    arquivo: Path,
    *,
    sobrescrever: bool,
    permitir_remoto: bool,
    run: Run | None = None,
) -> str:
    run = run or subprocess.run
    destino = validar_destino(url, permitir_remoto)
    validar_arquivo_custom(arquivo, run)
    pg_restore = exigir_cliente_16("pg_restore", run)
    # --dbname é obrigatório: sem ele o pg_restore não conecta (não lê PGDATABASE).
    # Só o nome do banco, nunca a URL, para a senha não ir na linha de comando.
    cmd = [pg_restore, "--dbname", destino.dbname, "--format=custom", "--no-password", "--no-owner",
           "--no-privileges", "--exit-on-error"]
    if sobrescrever:
        cmd.extend(["--clean", "--if-exists"])
    cmd.append(str(arquivo))
    if destino.password and destino.password in cmd:
        raise BackupErro("a senha do banco iria para a linha de comando do pg_restore")
    try:
        resultado = run(cmd, capture_output=True, text=True, env=ambiente_pg(destino, "sigpmf-restore-descartavel"))
    except OSError as exc:
        raise BackupErro(f"não foi possível executar pg_restore ({type(exc).__name__})") from None
    if resultado.returncode != 0:
        detalhe = texto_limpo((resultado.stderr or "")[-1500:], destino.password)
        raise BackupErro("pg_restore falhou" + (f": {detalhe}" if detalhe else ""))
    return destino.dbname


def _destino_da_linha(explicito: str | None, env: Mapping[str, str]) -> str:
    url = (explicito or env.get("SIGPMF_RESTORE_DATABASE_URL") or "").strip()
    if not url:
        raise RecusaRestore("defina --destino ou SIGPMF_RESTORE_DATABASE_URL")
    return url


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None, *, run: Run | None = None, cliente=None) -> int:
    silenciar_http_cliente()
    ambiente = os.environ if env is None else env
    parser = argparse.ArgumentParser(
        description="Restaura um dump custom (pg_dump -Fc) num Postgres descartável. Não usa o DATABASE_URL do app."
    )
    parser.add_argument("--arquivo", help="dump local no formato custom")
    parser.add_argument("--chave", help="chave do objeto no bucket B2 (não apaga o objeto)")
    parser.add_argument("--destino", help="URL postgresql do banco descartável; senão SIGPMF_RESTORE_DATABASE_URL")
    parser.add_argument("--sobrescrever", action="store_true", help="no banco descartável, pg_restore --clean --if-exists")
    parser.add_argument("--permitir-host-remoto", action="store_true",
                        help="permite host que não seja localhost, 127.0.0.1 ou ::1")
    try:
        args = parser.parse_args([] if argv is None else argv)
        url = _destino_da_linha(args.destino, ambiente)
        validar_destino(url, args.permitir_host_remoto)
        if bool(args.arquivo) == bool(args.chave):
            raise RecusaRestore("informe só um entre --arquivo e --chave")
        if args.arquivo:
            banco = restaurar_arquivo(
                url, Path(args.arquivo), sobrescrever=args.sobrescrever,
                permitir_remoto=args.permitir_host_remoto, run=run,
            )
        else:
            cfg = montar_config(ambiente)
            fd, nome = tempfile.mkstemp(prefix="sigpmf-restore-", suffix=".dump")
            os.close(fd)
            arquivo = Path(nome)
            try:
                baixar(cfg, args.chave, arquivo, cliente=cliente)
                banco = restaurar_arquivo(
                    url, arquivo, sobrescrever=args.sobrescrever,
                    permitir_remoto=args.permitir_host_remoto, run=run,
                )
            finally:
                arquivo.unlink(missing_ok=True)
    except RecusaRestore as exc:
        print(f"restore recusado: {exc}", file=sys.stderr)
        return 2
    except BackupErro as exc:
        print(f"restore falhou: {exc}", file=sys.stderr)
        return 1
    print(f"restore ok: banco={banco}")
    return 0

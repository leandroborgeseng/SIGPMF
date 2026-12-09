"""pg_dump custom antes do alembic, enviado ao B2 quando SIGPMF_BACKUP_B2=true.

Desligado (qualquer valor que não seja true): sai 0 sem ler o banco e sem rede.
Ligado e com falha: sai 1. O Dockerfile só roda `alembic upgrade head` se este processo sair 0.
"""
from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from app.backup.erros import BackupErro
from app.backup.s3 import TAMANHO_PARTE, DestinoS3, baixar_objeto, enviar_arquivo, novo_cliente
from app.core.seguranca_log import mascarar

ENDPOINT_PADRAO = "s3.us-east-005.backblazeb2.com"
REGIAO_PADRAO = "us-east-005"
PREFIXO_PADRAO = "sigpmf/pre-migrate/"
TIMEOUT_PADRAO = 3600
_SSL = {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}
_NOME_BANCO = re.compile(r"^[A-Za-z0-9_-]+$")
_SHA = re.compile(r"[0-9a-f]{7,40}")
_SUFIXO = re.compile(r"[0-9a-f]{8}")
Run = Callable[..., subprocess.CompletedProcess[str]]


@dataclass(frozen=True)
class DestinoPg:
    host: str
    port: str
    user: str
    password: str
    dbname: str
    sslmode: str | None

    def __repr__(self) -> str:
        return f"DestinoPg(host={self.host!r}, port={self.port!r}, user={self.user!r}, dbname={self.dbname!r})"


@dataclass(frozen=True)
class ConfigBackup:
    s3: DestinoS3
    prefix: str
    timeout_s: int
    diretorio: str | None

    def __repr__(self) -> str:
        return f"ConfigBackup(s3={self.s3!r}, prefix={self.prefix!r}, timeout_s={self.timeout_s}, diretorio={self.diretorio!r})"


@dataclass(frozen=True)
class ResultadoBackup:
    bucket: str
    endpoint: str
    chave: str
    bytes: int


def texto_limpo(texto: str, *segredos: str) -> str:
    saida = mascarar(texto or "")
    for segredo in segredos:
        if segredo and len(segredo) >= 8:
            saida = saida.replace(segredo, "***")
    return saida


def _presente(env: Mapping[str, str], nome: str) -> str:
    valor = (env.get(nome) or "").strip()
    if not valor:
        raise BackupErro(f"{nome} ausente")
    return valor


def _obrigatorio(env: Mapping[str, str], nome: str) -> str:
    valor = (env.get(nome) or "").strip()
    if not valor:
        raise BackupErro(f"{nome} ausente")
    if len(valor) < 8 or len(valor) > 256 or not re.fullmatch(r"[!-~]+", valor):
        raise BackupErro(f"{nome} inválido")
    return valor


def _endpoint(bruto: str | None) -> str:
    texto = (bruto or "").strip() or ENDPOINT_PADRAO
    if "://" in texto:
        if not texto.lower().startswith("https://"):
            raise BackupErro("SIGPMF_BACKUP_B2_ENDPOINT precisa ser https")
        texto = texto.split("://", 1)[1]
    texto = texto.split("/", 1)[0].strip().lower()
    if not re.fullmatch(r"[a-z0-9.-]+", texto) or ".." in texto or texto.startswith(".") or texto.endswith("."):
        raise BackupErro("SIGPMF_BACKUP_B2_ENDPOINT inválido")
    return texto


def _regiao(bruto: str | None, endpoint: str) -> str:
    texto = (bruto or "").strip().lower()
    if not texto:
        achado = re.fullmatch(r"s3\.([a-z0-9-]+)\.backblazeb2\.com", endpoint)
        texto = achado.group(1) if achado else ""
    if not texto or not re.fullmatch(r"[a-z0-9-]+", texto):
        raise BackupErro("defina SIGPMF_BACKUP_B2_REGION (ex.: us-east-005)")
    return texto


def _prefixo(bruto: str | None) -> str:
    texto = (bruto or "").strip() or PREFIXO_PADRAO
    if not texto.endswith("/"):
        texto += "/"
    if texto.startswith("/") or "\\" in texto or ".." in texto or "//" in texto:
        raise BackupErro("SIGPMF_BACKUP_B2_PREFIX inválido")
    if not re.fullmatch(r"[A-Za-z0-9._/-]+", texto):
        raise BackupErro("SIGPMF_BACKUP_B2_PREFIX inválido")
    partes = texto.split("/")
    if any(not parte or parte in {".", ".."} for parte in partes[:-1]) or partes[-1] != "":
        raise BackupErro("SIGPMF_BACKUP_B2_PREFIX inválido")
    return texto


def _timeout(bruto: str | None) -> int:
    texto = (bruto or "").strip()
    if not texto:
        return TIMEOUT_PADRAO
    if not re.fullmatch(r"\d+", texto):
        raise BackupErro("SIGPMF_BACKUP_B2_TIMEOUT_S inválido")
    valor = int(texto)
    if valor < 30 or valor > 86400:
        raise BackupErro("SIGPMF_BACKUP_B2_TIMEOUT_S fora de 30..86400")
    return valor


def _diretorio(bruto: str | None) -> str | None:
    texto = (bruto or "").strip()
    if not texto:
        return None
    if not os.path.isabs(texto) or not os.path.isdir(texto) or not os.access(texto, os.W_OK):
        raise BackupErro("SIGPMF_BACKUP_DIR precisa ser um diretório absoluto e gravável")
    return texto


def _bucket(bruto: str) -> str:
    texto = bruto.strip()
    # 6 a 50, letras/dígitos/hífen. ServidoresVPS entra; ponto e barra não.
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{4,48}[A-Za-z0-9]", texto):
        raise BackupErro("SIGPMF_BACKUP_B2_BUCKET inválido")
    return texto


def montar_config(env: Mapping[str, str]) -> ConfigBackup:
    endpoint = _endpoint(env.get("SIGPMF_BACKUP_B2_ENDPOINT"))
    destino = DestinoS3(
        key_id=_obrigatorio(env, "SIGPMF_BACKUP_B2_KEY_ID"),
        application_key=_obrigatorio(env, "SIGPMF_BACKUP_B2_APPLICATION_KEY"),
        bucket=_bucket(_presente(env, "SIGPMF_BACKUP_B2_BUCKET")),
        endpoint=endpoint,
        region=_regiao(env.get("SIGPMF_BACKUP_B2_REGION"), endpoint),
    )
    return ConfigBackup(
        destino,
        _prefixo(env.get("SIGPMF_BACKUP_B2_PREFIX")),
        _timeout(env.get("SIGPMF_BACKUP_B2_TIMEOUT_S")),
        _diretorio(env.get("SIGPMF_BACKUP_DIR")),
    )


def config_se_ligado(env: Mapping[str, str]) -> ConfigBackup | None:
    """None quando o backup está desligado. BackupErro quando true e a configuração não fecha."""
    flag = (env.get("SIGPMF_BACKUP_B2") or "").strip().lower()
    if flag != "true":
        return None
    return montar_config(env)


def sha_do_ambiente(env: Mapping[str, str]) -> str | None:
    """Igual a app.core.config._commit_sha: hex de 7 a 40. Outro valor vira sem-sha, sem ir para a chave."""
    for var in ("SOURCE_COMMIT", "GIT_SHA", "SIGPMF_BUILD_SHA"):
        valor = (env.get(var) or "").strip().lower()
        if _SHA.fullmatch(valor):
            return valor
    return None


def nome_objeto(prefixo: str, agora: datetime, sha: str | None, sufixo: str) -> str:
    if not _SUFIXO.fullmatch(sufixo):
        raise BackupErro("sufixo do objeto inválido")
    if sha is not None and not _SHA.fullmatch(sha):
        raise BackupErro("sha do objeto inválido")
    carimbo = agora.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    nome = f"sigpmf-{carimbo}-{sha or 'sem-sha'}-{sufixo}.dump"
    if not re.fullmatch(r"[A-Za-z0-9._-]+", nome):
        raise BackupErro("nome de objeto inválido")
    return prefixo + nome


def analisar_database_url(url: str) -> DestinoPg:
    bruto = (url or "").strip()
    if bruto.startswith("postgresql+"):
        bruto = "postgresql://" + bruto.split("://", 1)[1]
    if not bruto.startswith(("postgresql://", "postgres://")):
        raise BackupErro("a URL do Postgres precisa usar o esquema postgresql")
    partes = urlparse(bruto)
    if not partes.hostname or not partes.path or partes.path == "/":
        raise BackupErro("a URL do Postgres está sem host ou sem nome de banco")
    if partes.username is None:
        raise BackupErro("a URL do Postgres está sem usuário")
    host = partes.hostname
    usuario = unquote(partes.username)
    senha = unquote(partes.password or "")
    banco = unquote(partes.path.lstrip("/"))
    porta = str(partes.port or 5432)
    if re.search(r"[\s/\\]", host) or not _NOME_BANCO.fullmatch(usuario) or not _NOME_BANCO.fullmatch(banco):
        raise BackupErro("a URL do Postgres tem host, usuário ou banco inválido")
    if not porta.isdigit() or not (1 <= int(porta) <= 65535):
        raise BackupErro("a URL do Postgres tem porta inválida")
    if "\x00" in senha:
        raise BackupErro("a URL do Postgres é inválida")
    query = parse_qs(partes.query, keep_blank_values=True)
    extras = sorted(set(query) - {"sslmode"})
    if extras:
        raise BackupErro("a URL do Postgres tem parâmetros não suportados pelo backup: " + ", ".join(extras))
    sslmode = (query.get("sslmode") or [None])[0]
    if sslmode is not None and sslmode not in _SSL:
        raise BackupErro("a URL do Postgres tem sslmode inválido")
    return DestinoPg(host, porta, usuario, senha, banco, sslmode)


def _binario(nome: str) -> str:
    caminho = shutil.which(nome)
    if not caminho:
        raise BackupErro(f"{nome} não está no PATH; a imagem precisa do cliente PostgreSQL 16 ou mais novo")
    return caminho


def exigir_cliente_16(nome: str, run: Run) -> str:
    caminho = _binario(nome)
    try:
        resultado = run([caminho, "--version"], capture_output=True, text=True)
    except OSError as exc:
        raise BackupErro(f"não foi possível executar {nome} ({type(exc).__name__})") from None
    texto = ((resultado.stdout or "") + (resultado.stderr or "")).strip()
    achado = re.search(r"\(PostgreSQL\)\s+(\d+)\.", texto)
    if resultado.returncode != 0 or not achado or int(achado.group(1)) < 16:
        raise BackupErro(f"{nome} incompatível ({texto_limpo(texto) or 'sem versão'}): precisa ser PostgreSQL 16 ou mais novo")
    return caminho


def validar_arquivo_custom(caminho: Path, run: Run) -> int:
    if not caminho.is_file():
        raise BackupErro("arquivo de dump ausente")
    tamanho = caminho.stat().st_size
    with caminho.open("rb") as arquivo:
        magia = arquivo.read(5)
    if magia != b"PGDMP" or tamanho < 5:
        raise BackupErro("o arquivo não é um pg_dump no formato custom (PGDMP)")
    pg_restore = exigir_cliente_16("pg_restore", run)
    try:
        resultado = run([pg_restore, "--list", str(caminho)], capture_output=True, text=True)
    except OSError as exc:
        raise BackupErro(f"não foi possível executar pg_restore ({type(exc).__name__})") from None
    if resultado.returncode != 0:
        detalhe = texto_limpo((resultado.stderr or "")[-500:])
        raise BackupErro("pg_restore --list recusou o dump" + (f": {detalhe}" if detalhe else ""))
    return tamanho


def ambiente_pg(destino: DestinoPg, appname: str = "sigpmf-backup-pre-migracao") -> dict[str, str]:
    ambiente = os.environ.copy()
    ambiente.update({
        "PGHOST": destino.host,
        "PGPORT": destino.port,
        "PGUSER": destino.user,
        "PGDATABASE": destino.dbname,
        "PGAPPNAME": appname,
        "PGCONNECT_TIMEOUT": "15",
    })
    if destino.password:
        ambiente["PGPASSWORD"] = destino.password
    else:
        ambiente.pop("PGPASSWORD", None)
    if destino.sslmode:
        ambiente["PGSSLMODE"] = destino.sslmode
    return ambiente


def _rodar(run: Run, cmd: list[str], ambiente: dict[str, str], destino: DestinoPg) -> subprocess.CompletedProcess[str]:
    if destino.password and destino.password in cmd:
        raise BackupErro("a senha do banco iria para a linha de comando do pg_dump")
    try:
        return run(cmd, capture_output=True, text=True, env=ambiente)
    except OSError as exc:
        raise BackupErro(f"não foi possível executar {cmd[0]} ({type(exc).__name__})") from None


def executar_dump(destino: DestinoPg, caminho: Path, run: Run) -> None:
    pg_dump = exigir_cliente_16("pg_dump", run)
    resultado = _rodar(
        run,
        [pg_dump, "--format=custom", "--no-password", "--file", str(caminho)],
        ambiente_pg(destino),
        destino,
    )
    if resultado.returncode != 0:
        detalhe = texto_limpo((resultado.stderr or "")[-1500:], destino.password)
        raise BackupErro("pg_dump falhou" + (f": {detalhe}" if detalhe else ""))


def executar(
    cfg: ConfigBackup,
    env: Mapping[str, str],
    *,
    agora: datetime | None = None,
    sufixo: str | None = None,
    cliente: httpx.Client | None = None,
    run: Run | None = None,
    tamanho_parte: int = TAMANHO_PARTE,
) -> ResultadoBackup:
    """Dump, validação e upload. Apaga o arquivo local. Não apaga objeto no B2."""
    run = run or subprocess.run
    momento = agora or datetime.now(UTC)
    if momento.tzinfo is None:
        raise BackupErro("relógio do backup sem fuso")
    url = (env.get("DATABASE_URL") or "").strip()
    if not url:
        raise BackupErro("DATABASE_URL ausente; backup ligado não segue para a migração")
    destino = analisar_database_url(url)
    try:
        fd, nome = tempfile.mkstemp(prefix="sigpmf-pre-migrate-", suffix=".dump", dir=cfg.diretorio)
    except OSError as exc:
        raise BackupErro(f"não foi possível criar o arquivo temporário do dump ({type(exc).__name__})") from None
    os.close(fd)
    arquivo = Path(nome)
    proprio = cliente is None
    try:
        if cliente is None:
            cliente = novo_cliente(cfg.timeout_s)
        executar_dump(destino, arquivo, run)
        tamanho = validar_arquivo_custom(arquivo, run)
        chave = nome_objeto(cfg.prefix, momento, sha_do_ambiente(env), sufixo or secrets.token_hex(4))
        enviar_arquivo(cfg.s3, cliente, chave, arquivo, tamanho_parte=tamanho_parte, agora=momento)
    finally:
        arquivo.unlink(missing_ok=True)
        if proprio and cliente is not None:
            cliente.close()
    return ResultadoBackup(cfg.s3.bucket, cfg.s3.endpoint, chave, tamanho)


def baixar(cfg: ConfigBackup, chave: str, caminho: Path, *, cliente: httpx.Client | None = None, agora: datetime | None = None) -> None:
    if not re.fullmatch(r"[A-Za-z0-9._/-]+", chave) or chave.startswith("/") or ".." in chave:
        raise BackupErro("chave de objeto inválida")
    proprio = cliente is None
    cliente = cliente or novo_cliente(cfg.timeout_s)
    try:
        baixar_objeto(cfg.s3, cliente, chave, caminho, agora=agora)
    finally:
        if proprio:
            cliente.close()


def silenciar_http_cliente() -> None:
    import logging
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def main(
    argv: list[str] | None = None,
    env: Mapping[str, str] | None = None,
    *,
    cliente: httpx.Client | None = None,
    run: Run | None = None,
    agora: datetime | None = None,
    sufixo: str | None = None,
    tamanho_parte: int = TAMANHO_PARTE,
) -> int:
    if argv:
        print("backup B2 não aceita argumentos", file=sys.stderr)
        return 1
    silenciar_http_cliente()
    ambiente = os.environ if env is None else env
    try:
        cfg = config_se_ligado(ambiente)
    except BackupErro as exc:
        print(f"backup B2 falhou; a migração não vai rodar: {exc}", file=sys.stderr)
        return 1
    if cfg is None:
        print("backup B2 desligado (SIGPMF_BACKUP_B2 não é true); migração segue sem dump novo")
        return 0
    try:
        resultado = executar(cfg, ambiente, agora=agora, sufixo=sufixo, cliente=cliente, run=run, tamanho_parte=tamanho_parte)
    except BackupErro as exc:
        print(f"backup B2 falhou; a migração não vai rodar: {exc}", file=sys.stderr)
        return 1
    print(
        "backup B2 ok antes da migração: "
        f"bucket={resultado.bucket} endpoint={resultado.endpoint} chave={resultado.chave} bytes={resultado.bytes}"
    )
    return 0

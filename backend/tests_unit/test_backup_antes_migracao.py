"""Backup pg_dump antes da migração (item 9). Sem banco de produção e sem rede no B2.

Cobre o boot desligado, a falha que impede a migração, o upload que não apaga objeto
e a recusa do restore fora de um banco descartável. O ensaio com Postgres local roda
quando o cliente 16 está instalado.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import httpx
import pytest
import yaml

from app.backup import pre_migracao, restaurar, s3
from app.backup.s3 import DestinoS3

BACKEND = Path(__file__).resolve().parents[1]
RAIZ = BACKEND.parent
CHAVE = "chave-falsa-b2"
AGORA = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
ASSINATURA_PUT = (
    "AWS4-HMAC-SHA256 "
    "Credential=id-falso-b2/20130524/us-east-005/s3/aws4_request, "
    "SignedHeaders=content-type;host;x-amz-content-sha256;x-amz-date, "
    "Signature=6e09c5a96f9df5ba14915d10a88fe7eefa3c278a96d0a799cd805115936835b6"
)


def _ligado(**extra: str) -> dict[str, str]:
    base = {
        "SIGPMF_BACKUP_B2": "true",
        "SIGPMF_BACKUP_B2_KEY_ID": "id-falso-b2",
        "SIGPMF_BACKUP_B2_APPLICATION_KEY": CHAVE,
        "SIGPMF_BACKUP_B2_BUCKET": "bucket-teste",
        "DATABASE_URL": "postgresql+psycopg://sigpmf:segredo-falso@postgres:5432/sigpmf",
        "SOURCE_COMMIT": "f945bb1385fb",
    }
    base.update(extra)
    return base


def _which_falso(monkeypatch) -> None:
    monkeypatch.setattr(pre_migracao.shutil, "which", lambda nome: f"/usr/bin/{nome}")


def _versao_16(cmd, **kwargs):
    return subprocess.CompletedProcess(cmd, 0, "pg_dump (PostgreSQL) 16.16\n", "")


def _cliente(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_cliente_http_nao_usa_proxy_do_ambiente(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    cliente = s3.novo_cliente(30)
    try:
        assert cliente.trust_env is False
    finally:
        cliente.close()


def test_sha256_vazio_e_parte_de_producao():
    assert s3.sha256_hex(b"") == s3.SHA256_VAZIO
    assert s3.TAMANHO_PARTE >= 5 * 1024 * 1024


def test_assinatura_put_congelada():
    destino = DestinoS3("id-falso-b2", CHAVE, "bucket-teste", "s3.us-east-005.backblazeb2.com", "us-east-005")
    url, cabecalhos = s3.montar_pedido(
        destino, "PUT", "sigpmf/pre-migrate/arquivo.dump", b"PGDMP-teste", None,
        "application/octet-stream", datetime(2013, 5, 24, tzinfo=UTC),
    )
    assert url == "https://s3.us-east-005.backblazeb2.com/bucket-teste/sigpmf/pre-migrate/arquivo.dump"
    assert cabecalhos["authorization"] == ASSINATURA_PUT
    assert CHAVE not in cabecalhos["authorization"]


def test_cliente_s3_nao_apaga_objeto_concluido():
    texto = (BACKEND / "app/backup/s3.py").read_text(encoding="utf-8")
    assert "DeleteObject" not in texto
    assert texto.count('"DELETE"') == 1


def test_desligado_nao_chama_pg_dump_nem_rede(capsys):
    def boom(*_a, **_k):
        raise AssertionError("backup desligado não chama processo nem rede")

    for flag in (None, "", "false", "FALSE", "yes", "1", "on"):
        env = {} if flag is None else {"SIGPMF_BACKUP_B2": flag, "SIGPMF_BACKUP_B2_KEY_ID": "id-falso-b2"}
        assert pre_migracao.main(env=env, run=boom, cliente=_cliente(boom)) == 0
    saida = capsys.readouterr().out
    assert "desligado" in saida
    assert "migração segue sem dump novo" in saida


def test_true_sem_credencial_falha_antes_da_migracao(capsys):
    def boom(*_a, **_k):
        raise AssertionError("configuração incompleta não chega no pg_dump")

    rc = pre_migracao.main(env={"SIGPMF_BACKUP_B2": "True", "SIGPMF_BACKUP_B2_BUCKET": "ServidoresVPS"}, run=boom)
    err = capsys.readouterr().err
    assert rc == 1
    assert "a migração não vai rodar" in err
    assert "SIGPMF_BACKUP_B2_KEY_ID" in err
    assert "ServidoresVPS" not in err


def test_prefixo_e_endpoint_invalidos_falham_antes_do_dump(capsys):
    def boom(*_a, **_k):
        raise AssertionError("não devia chamar pg_dump")

    assert pre_migracao.main(env=_ligado(SIGPMF_BACKUP_B2_PREFIX="../etc/"), run=boom) == 1
    assert pre_migracao.main(env=_ligado(SIGPMF_BACKUP_B2_ENDPOINT="http://s3.us-east-005.backblazeb2.com"), run=boom) == 1
    assert pre_migracao.main(env=_ligado(SIGPMF_BACKUP_B2_TIMEOUT_S="abc"), run=boom) == 1
    err = capsys.readouterr().err
    assert err.count("a migração não vai rodar") == 3


def test_config_padrao_aponta_para_o_bucket_documentado():
    cfg = pre_migracao.montar_config({
        "SIGPMF_BACKUP_B2_KEY_ID": "id-falso-b2",
        "SIGPMF_BACKUP_B2_APPLICATION_KEY": CHAVE,
        "SIGPMF_BACKUP_B2_BUCKET": "ServidoresVPS",
    })
    assert cfg.s3.endpoint == "s3.us-east-005.backblazeb2.com"
    assert cfg.s3.region == "us-east-005"
    assert cfg.prefix == "sigpmf/pre-migrate/"
    assert cfg.s3.bucket == "ServidoresVPS"
    assert CHAVE not in repr(cfg)
    assert "id-falso-b2" not in repr(cfg)


def test_url_do_banco_nao_poe_senha_no_repr():
    senha = "segredo/com espaço"
    url = "postgresql+psycopg://sigpmf:" + quote(senha, safe="") + "@Postgres:5432/sigpmf?sslmode=require"
    destino = pre_migracao.analisar_database_url(url)
    assert destino.password == senha
    assert destino.host == "postgres"
    assert destino.sslmode == "require"
    assert senha not in repr(destino)


def test_dump_ok_envia_custom_e_apaga_o_local(monkeypatch, capsys):
    _which_falso(monkeypatch)
    arquivos: list[Path] = []
    pedidos: list[httpx.Request] = []

    def run(cmd, **kwargs):
        if "--version" in cmd:
            return _versao_16(cmd)
        if "--file" in cmd:
            caminho = Path(cmd[cmd.index("--file") + 1])
            arquivos.append(caminho)
            caminho.write_bytes(b"PGDMP" + b"\x00" * 16)
            assert kwargs["env"]["PGPASSWORD"] == "segredo-falso"
            assert kwargs["env"]["PGDATABASE"] == "sigpmf"
            assert "segredo-falso" not in cmd
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if "--list" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "0; 0 0 TABLE public ensaio\n", "")
        raise AssertionError(cmd)

    def handler(request: httpx.Request) -> httpx.Response:
        pedidos.append(request)
        assert request.method != "DELETE"
        return httpx.Response(200)

    rc = pre_migracao.main(
        env=_ligado(SOURCE_COMMIT="$(rm -rf /)"),
        run=run,
        cliente=_cliente(handler),
        agora=AGORA,
        sufixo="deadbeef",
    )
    saida = capsys.readouterr().out
    assert rc == 0
    assert len(pedidos) == 1 and pedidos[0].method == "PUT"
    assert pedidos[0].content.startswith(b"PGDMP")
    assert CHAVE not in pedidos[0].headers["authorization"]
    assert "sigpmf-20261209T120000Z-sem-sha-deadbeef.dump" in str(pedidos[0].url)
    assert "$(rm" not in saida
    assert "segredo-falso" not in saida
    assert CHAVE not in saida
    assert "antes da migração" in saida
    assert arquivos and not arquivos[0].exists()


def test_pg_dump_falho_nao_envia_e_mascara_senha(monkeypatch, capsys):
    _which_falso(monkeypatch)
    pedidos: list[str] = []

    def run(cmd, **_kwargs):
        if "--version" in cmd:
            return _versao_16(cmd)
        return subprocess.CompletedProcess(cmd, 1, "", "password=segredo-falso falhou")

    def handler(request: httpx.Request) -> httpx.Response:
        pedidos.append(request.method)
        return httpx.Response(200)

    rc = pre_migracao.main(env=_ligado(), run=run, cliente=_cliente(handler), agora=AGORA, sufixo="deadbeef")
    err = capsys.readouterr().err
    assert rc == 1
    assert pedidos == []
    assert "a migração não vai rodar" in err
    assert "segredo-falso" not in err
    assert "pg_dump falhou" in err


def test_upload_falho_apaga_o_local_e_nao_migra(monkeypatch, capsys):
    _which_falso(monkeypatch)
    arquivos: list[Path] = []

    def run(cmd, **_kwargs):
        if "--version" in cmd:
            return _versao_16(cmd)
        if "--file" in cmd:
            caminho = Path(cmd[cmd.index("--file") + 1])
            arquivos.append(caminho)
            caminho.write_bytes(b"PGDMP" + b"\x00" * 8)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if "--list" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "toc\n", "")
        raise AssertionError(cmd)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, content=b"<Error><Code>AccessDenied</Code></Error>")

    rc = pre_migracao.main(env=_ligado(), run=run, cliente=_cliente(handler), agora=AGORA, sufixo="deadbeef")
    err = capsys.readouterr().err
    assert rc == 1
    assert "HTTP 403 (AccessDenied)" in err
    assert "a migração não vai rodar" in err
    assert CHAVE not in err
    assert arquivos and not arquivos[0].exists()


def test_cliente_15_falha_antes_da_migracao(monkeypatch, capsys):
    _which_falso(monkeypatch)

    def run(cmd, **_kwargs):
        return subprocess.CompletedProcess(cmd, 0, "pg_dump (PostgreSQL) 15.8\n", "")

    rc = pre_migracao.main(env=_ligado(), run=run, agora=AGORA, sufixo="deadbeef")
    assert rc == 1
    assert "16 ou mais novo" in capsys.readouterr().err


def test_multipart_que_falha_aborta_sem_concluir(tmp_path):
    destino = DestinoS3("id-falso-b2", CHAVE, "bucket-teste", "s3.us-east-005.backblazeb2.com", "us-east-005")
    arquivo = tmp_path / "dump.bin"
    arquivo.write_bytes(b"PGDMP" + b"xx")
    chamadas: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        chamadas.append((request.method, str(request.url)))
        if request.method == "POST" and "uploads=" in str(request.url):
            corpo = b"<InitiateMultipartUploadResult><UploadId>upload-teste-1</UploadId></InitiateMultipartUploadResult>"
            return httpx.Response(200, content=corpo)
        if request.method == "PUT":
            puts = sum(1 for metodo, _url in chamadas if metodo == "PUT")
            if puts >= 2:
                return httpx.Response(500, content=b"<Error><Code>InternalError</Code></Error>")
            return httpx.Response(200, headers={"ETag": '"aabbcc"'})
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(500, content=b"inesperado")

    with pytest.raises(s3.BackupErro, match="HTTP 500"):
        s3.enviar_arquivo(destino, _cliente(handler), "sigpmf/pre-migrate/arquivo.dump", arquivo, tamanho_parte=4, agora=AGORA)
    metodos = [metodo for metodo, _url in chamadas]
    assert metodos == ["POST", "PUT", "PUT", "DELETE"]
    assert "uploadId=upload-teste-1" in chamadas[-1][1]
    assert not any("Complete" in url for _metodo, url in chamadas)


def test_multipart_concluido_nao_chama_delete(tmp_path):
    destino = DestinoS3("id-falso-b2", CHAVE, "bucket-teste", "s3.us-east-005.backblazeb2.com", "us-east-005")
    arquivo = tmp_path / "dump.bin"
    arquivo.write_bytes(b"PGDMPxxxx")  # 9 bytes, partes de 4
    corpos: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE":
            raise AssertionError("multipart concluído não apaga")
        if request.method == "POST" and "uploads=" in str(request.url) and "uploadId=" not in str(request.url):
            return httpx.Response(200, content=b"<UploadId>upload-teste-2</UploadId>")
        if request.method == "PUT":
            return httpx.Response(200, headers={"ETag": '"aabbcc"'})
        corpos.append(request.content)
        return httpx.Response(200)

    s3.enviar_arquivo(destino, _cliente(handler), "sigpmf/pre-migrate/arquivo.dump", arquivo, tamanho_parte=4, agora=AGORA)
    assert b"<PartNumber>1</PartNumber>" in corpos[-1]
    assert b"<PartNumber>3</PartNumber>" in corpos[-1]
    assert b"<ETag>\"aabbcc\"</ETag>" in corpos[-1]


def test_restore_recusa_banco_de_producao_e_host_remoto(capsys):
    def boom(*_a, **_k):
        raise AssertionError("recusa não chama pg_restore")

    rc = restaurar.main(
        ["--arquivo", "/tmp/nao-precisa.dump", "--destino", "postgresql://ensaio:segredo-falso@127.0.0.1/sigpmf"],
        env={"DATABASE_URL": "postgresql://sigpmf:segredo-falso@postgres:5432/sigpmf"},
        run=boom,
    )
    assert rc == 2
    rc = restaurar.main(
        ["--arquivo", "/tmp/nao-precisa.dump",
         "--destino", "postgresql://ensaio:segredo-falso@postgres:5432/sigpmf_ensaio"],
        env={},
        run=boom,
    )
    err = capsys.readouterr().err
    assert rc == 2
    assert "destino recusado" in err
    assert "segredo-falso" not in err
    assert restaurar.main([], env={}) == 2


def test_restore_em_banco_descartavel_nao_usa_database_url(tmp_path, monkeypatch, capsys):
    _which_falso(monkeypatch)
    dump = tmp_path / "ensaio.dump"
    dump.write_bytes(b"PGDMP" + b"\x00" * 12)
    vistos: list[list[str]] = []

    def run(cmd, **kwargs):
        vistos.append(cmd)
        if "--version" in cmd or "--list" in cmd:
            return _versao_16(cmd)
        assert kwargs["env"]["PGDATABASE"] == "sigpmf_ensaio"
        assert kwargs["env"]["PGHOST"] == "127.0.0.1"
        assert kwargs["env"]["PGPASSWORD"] == "segredo-falso"
        assert "segredo-falso" not in cmd
        assert "--dbname" in cmd and cmd[cmd.index("--dbname") + 1] == "sigpmf_ensaio"
        assert not any(parte.startswith("postgresql://") for parte in cmd)
        assert "--clean" not in cmd
        return subprocess.CompletedProcess(cmd, 0, "", "")

    rc = restaurar.main(
        ["--arquivo", str(dump), "--destino", "postgresql://ensaio:segredo-falso@127.0.0.1:5432/sigpmf_ensaio"],
        env={"DATABASE_URL": "postgresql://sigpmf:outra-senha-falsa@postgres:5432/sigpmf"},
        run=run,
    )
    saida = capsys.readouterr().out
    assert rc == 0
    assert "restore ok: banco=sigpmf_ensaio" in saida
    assert "outra-senha-falsa" not in saida
    assert any("--exit-on-error" in cmd for cmd in vistos)


def test_restore_sobrescrever_poe_clean_so_no_descartavel(tmp_path, monkeypatch):
    _which_falso(monkeypatch)
    dump = tmp_path / "ensaio.dump"
    dump.write_bytes(b"PGDMP" + b"\x00" * 8)

    def run(cmd, **kwargs):
        if "--version" in cmd or "--list" in cmd:
            return _versao_16(cmd)
        assert "--clean" in cmd and "--if-exists" in cmd
        assert kwargs["env"]["PGDATABASE"] == "sigpmf_ensaio"
        return subprocess.CompletedProcess(cmd, 0, "", "")

    rc = restaurar.main(
        ["--arquivo", str(dump), "--sobrescrever",
         "--destino", "postgresql://ensaio:segredo-falso@127.0.0.1/sigpmf_ensaio"],
        env={},
        run=run,
    )
    assert rc == 0


def test_download_do_b2_nao_apaga_o_objeto(tmp_path, monkeypatch):
    _which_falso(monkeypatch)
    metodos: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        metodos.append(request.method)
        assert request.method == "GET"
        return httpx.Response(200, content=b"PGDMP" + b"\x00" * 8)

    def run(cmd, **kwargs):
        if "--version" in cmd or "--list" in cmd:
            return _versao_16(cmd)
        assert kwargs["env"]["PGDATABASE"] == "sigpmf_ensaio"
        return subprocess.CompletedProcess(cmd, 0, "", "")

    rc = restaurar.main(
        ["--chave", "sigpmf/pre-migrate/arquivo.dump"],
        env={
            **_ligado(),
            "SIGPMF_BACKUP_B2": "false",
            "SIGPMF_RESTORE_DATABASE_URL": "postgresql://ensaio:segredo-falso@127.0.0.1/sigpmf_ensaio",
        },
        run=run,
        cliente=_cliente(handler),
    )
    assert rc == 0
    assert metodos == ["GET"]
    assert not list(tmp_path.glob("sigpmf-restore-*"))


def test_cli_desligado_e_ligado_sem_chave():
    base = {k: v for k, v in os.environ.items() if not k.startswith("SIGPMF_BACKUP")}
    desligado = subprocess.run(
        [sys.executable, "-m", "scripts.backup_antes_migracao"],
        cwd=BACKEND, env={**base, "SIGPMF_BACKUP_B2": "false"}, capture_output=True, text=True, check=False,
    )
    assert desligado.returncode == 0
    assert "desligado" in desligado.stdout
    ligado = subprocess.run(
        [sys.executable, "-m", "scripts.backup_antes_migracao"],
        cwd=BACKEND, env={**base, "SIGPMF_BACKUP_B2": "true"}, capture_output=True, text=True, check=False,
    )
    assert ligado.returncode == 1
    assert "a migração não vai rodar" in ligado.stderr


def test_dockerfile_faz_backup_antes_do_alembic():
    texto = (BACKEND / "Dockerfile").read_text(encoding="utf-8")
    comando = re.search(r'CMD \["sh", "-c", "([^"]+)"\]', texto)
    assert comando
    partes = [p.strip() for p in comando.group(1).split("&&")]
    assert partes[0] == "python -m scripts.backup_antes_migracao"
    assert partes[1] == "alembic upgrade head"
    assert partes[2].startswith("exec uvicorn")
    assert "postgresql-client-16" in texto
    assert "restaurar_backup" not in texto


def test_compose_repassa_variaveis_vazias_e_mantem_start_period():
    compose = yaml.safe_load((RAIZ / "docker-compose.yml").read_text(encoding="utf-8"))
    ambiente = compose["services"]["backend"]["environment"]
    for nome in (
        "SIGPMF_BACKUP_B2", "SIGPMF_BACKUP_B2_KEY_ID", "SIGPMF_BACKUP_B2_APPLICATION_KEY",
        "SIGPMF_BACKUP_B2_BUCKET", "SIGPMF_BACKUP_B2_ENDPOINT", "SIGPMF_BACKUP_B2_REGION",
        "SIGPMF_BACKUP_B2_PREFIX", "SIGPMF_BACKUP_B2_TIMEOUT_S", "SIGPMF_BACKUP_DIR",
    ):
        assert ambiente[nome] == f"${{{nome}:-}}"
    assert compose["services"]["backend"]["healthcheck"]["start_period"] == "${SIGPMF_BACKEND_START_PERIOD:-20s}"


def test_exemplo_e_operations_sem_segredo():
    exemplo = (RAIZ / ".env.example").read_text(encoding="utf-8")
    assert re.search(r"^SIGPMF_BACKUP_B2=false$", exemplo, re.M)
    assert re.search(r"^SIGPMF_BACKUP_B2_APPLICATION_KEY=$", exemplo, re.M)
    assert re.search(r"^SIGPMF_BACKUP_B2_KEY_ID=$", exemplo, re.M)
    assert "AKIA" not in exemplo
    docs = (RAIZ / "docs/OPERATIONS.md").read_text(encoding="utf-8")
    for nome in (
        "SIGPMF_BACKUP_B2_KEY_ID", "SIGPMF_BACKUP_B2_APPLICATION_KEY", "SIGPMF_BACKUP_B2_BUCKET",
        "s3.us-east-005.backblazeb2.com", "ServidoresVPS", "a migração não vai rodar",
        "scripts/ensaiar_restore_backup.sh",
    ):
        assert nome in docs
    assert "DeleteObject" in docs


def _tem_postgres_local() -> bool:
    if shutil.which("pg_dump") is None:
        return False
    if shutil.which("initdb"):
        return True
    return any(Path("/usr/lib/postgresql").glob("*/bin/initdb"))


@pytest.mark.skipif(not _tem_postgres_local(), reason="sem Postgres local para o ensaio")
def test_ensaio_restore_em_postgres_descartavel():
    resultado = subprocess.run(
        ["bash", str(RAIZ / "scripts/ensaiar_restore_backup.sh")],
        cwd=RAIZ,
        env={**os.environ, "SIGPMF_PYTHON": sys.executable},
        capture_output=True, text=True, timeout=180, check=False,
    )
    assert resultado.returncode == 0, resultado.stdout + resultado.stderr
    assert "RECUSADO" in resultado.stdout
    assert "ENSAIO_RESTORE_OK" in resultado.stdout
    assert "ZZTESTE-restore-ensaio" in resultado.stdout
    assert "ensaio-so-neste-cluster" not in resultado.stdout + resultado.stderr

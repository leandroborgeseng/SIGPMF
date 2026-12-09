"""Envio e download no S3 compatível do Backblaze B2 (SigV4, path-style).

Um backup concluído não é apagado daqui. O único DELETE é o abort de um multipart
que este processo abriu e não conseguiu concluir.
"""
from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import httpx

from app.backup.erros import BackupErro

TAMANHO_PARTE = 8 * 1024 * 1024
SHA256_VAZIO = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
_ETAG = re.compile(r'"[0-9a-fA-F-]+"|[0-9a-fA-F-]+')
_UPLOAD_ID = re.compile(br"<UploadId>([A-Za-z0-9+/=._-]{1,1024})</UploadId>")
_CODIGO = re.compile(br"<Code>([A-Za-z0-9]+)</Code>")


class DestinoS3:
    """Destino do objeto. O repr não inclui key id nem application key."""

    def __init__(self, key_id: str, application_key: str, bucket: str, endpoint: str, region: str):
        self.key_id = key_id
        self.application_key = application_key
        self.bucket = bucket
        self.endpoint = endpoint
        self.region = region

    def __repr__(self) -> str:
        return f"DestinoS3(bucket={self.bucket!r}, endpoint={self.endpoint!r}, region={self.region!r})"


def novo_cliente(timeout_s: int) -> httpx.Client:
    """Cliente sem proxy do ambiente: o dump não segue HTTP_PROXY."""
    return httpx.Client(
        timeout=httpx.Timeout(float(timeout_s), connect=min(30.0, float(timeout_s))),
        follow_redirects=False,
        trust_env=False,
    )


def codificar(valor: str) -> str:
    return quote(valor, safe="-_.~")


def sha256_hex(dados: bytes) -> str:
    return hashlib.sha256(dados).hexdigest()


def _cabecalhos(cabecalhos: Mapping[str, str]) -> list[tuple[str, str]]:
    norm = [(nome.lower().strip(), " ".join(valor.strip().split())) for nome, valor in cabecalhos.items()]
    norm.sort()
    return norm


def pedido_canonico(metodo: str, uri: str, query: str, cabecalhos: list[tuple[str, str]], corpo_hash: str) -> tuple[str, str]:
    bloco = "".join(f"{nome}:{valor}\n" for nome, valor in cabecalhos)
    assinados = ";".join(nome for nome, _ in cabecalhos)
    # bloco já termina em quebra de linha; a quebra extra separa os cabeçalhos da lista assinada (SigV4).
    canonico = f"{metodo}\n{uri}\n{query}\n{bloco}\n{assinados}\n{corpo_hash}"
    return canonico, assinados


def query_canonica(query: Mapping[str, str] | None) -> str:
    if not query:
        return ""
    return "&".join(f"{codificar(chave)}={codificar(query[chave])}" for chave in sorted(query))


def assinatura_sigv4(
    *,
    metodo: str,
    uri: str,
    query: str,
    cabecalhos: Mapping[str, str],
    corpo_hash: str,
    segredo: str,
    data_hora: str,
    regiao: str,
    servico: str = "s3",
) -> tuple[str, str]:
    """Devolve (assinatura hex, signed headers). data_hora é AAAAMMDDT HHMMSSZ."""
    lista = _cabecalhos(cabecalhos)
    canonico, assinados = pedido_canonico(metodo, uri, query, lista, corpo_hash)
    data = data_hora[:8]
    escopo = f"{data}/{regiao}/{servico}/aws4_request"
    string_to_sign = "\n".join(("AWS4-HMAC-SHA256", data_hora, escopo, sha256_hex(canonico.encode("utf-8"))))
    chave = ("AWS4" + segredo).encode("utf-8")
    for pedaco in (data, regiao, servico, "aws4_request"):
        chave = hmac.new(chave, pedaco.encode("utf-8"), hashlib.sha256).digest()
    assinatura = hmac.new(chave, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    return assinatura, assinados


def uri_do_objeto(bucket: str, chave: str) -> str:
    partes = [codificar(bucket), *[codificar(pedaco) for pedaco in chave.split("/")]]
    return "/" + "/".join(partes)


def _url(endpoint: str, uri: str, query: str) -> str:
    base = f"https://{endpoint}{uri}"
    return f"{base}?{query}" if query else base


def _autorizacao(destino: DestinoS3, assinatura: str, assinados: str, data_hora: str) -> str:
    escopo = f"{data_hora[:8]}/{destino.region}/s3/aws4_request"
    return (
        "AWS4-HMAC-SHA256 "
        f"Credential={destino.key_id}/{escopo}, "
        f"SignedHeaders={assinados}, "
        f"Signature={assinatura}"
    )


def _data_hora(agora: datetime | None) -> str:
    momento = agora or datetime.now(UTC)
    if momento.tzinfo is None:
        raise BackupErro("relógio do backup sem fuso")
    return momento.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def montar_pedido(
    destino: DestinoS3,
    metodo: str,
    chave: str,
    corpo: bytes,
    query: Mapping[str, str] | None,
    content_type: str | None,
    agora: datetime | None,
) -> tuple[str, dict[str, str]]:
    data_hora = _data_hora(agora)
    uri = uri_do_objeto(destino.bucket, chave)
    qs = query_canonica(query)
    corpo_hash = sha256_hex(corpo)
    cabecalhos = {
        "host": destino.endpoint,
        "x-amz-content-sha256": corpo_hash,
        "x-amz-date": data_hora,
    }
    if content_type:
        cabecalhos["content-type"] = content_type
    assinatura, assinados = assinatura_sigv4(
        metodo=metodo,
        uri=uri,
        query=qs,
        cabecalhos=cabecalhos,
        corpo_hash=corpo_hash,
        segredo=destino.application_key,
        data_hora=data_hora,
        regiao=destino.region,
    )
    cabecalhos["authorization"] = _autorizacao(destino, assinatura, assinados, data_hora)
    return _url(destino.endpoint, uri, qs), cabecalhos


def _codigo_erro(corpo: bytes) -> str:
    achado = _CODIGO.search(corpo)
    return achado.group(1).decode() if achado else ""


def _recusar(resposta: httpx.Response, metodo: str) -> None:
    if resposta.status_code < 300:
        return
    codigo = _codigo_erro(resposta.content)
    extra = f" ({codigo})" if codigo else ""
    raise BackupErro(f"B2 respondeu HTTP {resposta.status_code}{extra} em {metodo}")


def pedido(
    destino: DestinoS3,
    cliente: httpx.Client,
    metodo: str,
    chave: str,
    corpo: bytes,
    query: Mapping[str, str] | None = None,
    content_type: str | None = None,
    agora: datetime | None = None,
) -> httpx.Response:
    url, cabecalhos = montar_pedido(destino, metodo, chave, corpo, query, content_type, agora)
    try:
        resposta = cliente.request(metodo, url, content=corpo, headers=cabecalhos)
    except httpx.HTTPError as exc:
        raise BackupErro(f"falha de rede ao falar com o B2 ({type(exc).__name__})") from None
    _recusar(resposta, metodo)
    return resposta


def _etag(resposta: httpx.Response) -> str:
    etag = (resposta.headers.get("etag") or "").strip()
    if not _ETAG.fullmatch(etag):
        raise BackupErro("B2 devolveu ETag inesperado")
    if not etag.startswith('"'):
        etag = f'"{etag}"'
    return etag


def _upload_id(corpo: bytes) -> str:
    achado = _UPLOAD_ID.search(corpo)
    if not achado:
        raise BackupErro("B2 não devolveu UploadId")
    return achado.group(1).decode()


def _abortar(destino: DestinoS3, cliente: httpx.Client, chave: str, upload_id: str, agora: datetime | None) -> None:
    pedido(destino, cliente, "DELETE", chave, b"", {"uploadId": upload_id}, agora=agora)


def enviar_arquivo(
    destino: DestinoS3,
    cliente: httpx.Client,
    chave: str,
    caminho: Path,
    *,
    tamanho_parte: int = TAMANHO_PARTE,
    agora: datetime | None = None,
) -> None:
    """PUT único até `tamanho_parte`; acima disso, multipart. Não apaga objeto já gravado."""
    tamanho = caminho.stat().st_size
    if tamanho <= 0:
        raise BackupErro("dump vazio")
    if tamanho <= tamanho_parte:
        pedido(
            destino, cliente, "PUT", chave, caminho.read_bytes(),
            content_type="application/octet-stream", agora=agora,
        )
        return
    inicio = pedido(destino, cliente, "POST", chave, b"", {"uploads": ""}, agora=agora)
    upload_id = _upload_id(inicio.content)
    partes: list[tuple[int, str]] = []
    try:
        with caminho.open("rb") as arquivo:
            numero = 1
            while True:
                bloco = arquivo.read(tamanho_parte)
                if not bloco:
                    break
                resposta = pedido(
                    destino, cliente, "PUT", chave, bloco,
                    {"partNumber": str(numero), "uploadId": upload_id},
                    content_type="application/octet-stream", agora=agora,
                )
                partes.append((numero, _etag(resposta)))
                numero += 1
        if not partes:
            raise BackupErro("dump vazio no envio")
        xml = ["<CompleteMultipartUpload>"]
        for numero, etag in partes:
            # ETag já passou por _etag (só hex, hífen e aspas). O S3 espera as aspas literais.
            xml.append(f"<Part><PartNumber>{numero}</PartNumber><ETag>{etag}</ETag></Part>")
        xml.append("</CompleteMultipartUpload>")
        pedido(
            destino, cliente, "POST", chave, "".join(xml).encode("utf-8"),
            {"uploadId": upload_id}, content_type="application/xml", agora=agora,
        )
    except BackupErro as exc:
        try:
            _abortar(destino, cliente, chave, upload_id, agora)
        except BackupErro:
            raise BackupErro(f"{exc}; abort do multipart incompleto também falhou") from None
        raise


def baixar_objeto(destino: DestinoS3, cliente: httpx.Client, chave: str, caminho: Path, agora: datetime | None = None) -> None:
    """GET do objeto para um arquivo local. Não apaga o objeto no B2."""
    url, cabecalhos = montar_pedido(destino, "GET", chave, b"", None, None, agora)
    try:
        with cliente.stream("GET", url, headers=cabecalhos) as resposta:
            if resposta.status_code >= 300:
                corpo = resposta.read()
                codigo = _codigo_erro(corpo)
                extra = f" ({codigo})" if codigo else ""
                raise BackupErro(f"B2 respondeu HTTP {resposta.status_code}{extra} em GET")
            with caminho.open("wb") as arquivo:
                for bloco in resposta.iter_bytes():
                    arquivo.write(bloco)
    except BackupErro:
        caminho.unlink(missing_ok=True)
        raise
    except httpx.HTTPError as exc:
        caminho.unlink(missing_ok=True)
        raise BackupErro(f"falha de rede ao baixar o dump ({type(exc).__name__})") from None

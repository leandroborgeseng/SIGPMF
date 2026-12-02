"""Carga completa REAL por conector (Saúde e Cemitério). Não usa a carga sintética (essa é só dev/test).

Aceite TL/Tester/Analista (CC1-CC5):
- Liberada só para admin, com a última amostra do conector sem erro e bronze > 0 (motivo visível se não).
- Leitura só pelo guard (um SELECT/WITH por vez, ROLLBACK após cada consulta, timeout da conexão), só com as
  colunas da política (allowlist; nada de CID/senha). Paginação keyset pela chave do mapeamento
  (WHERE chave > última ORDER BY chave, chave composta em ordem lexicográfica, parametrizado), lote limitado (CARGA_COMPLETA_LOTE, teto 5000) e pausa entre lotes
  (CARGA_COMPLETA_PAUSA_MS).
- Cada lote grava bronze + checkpoint numa única transação: reexecutar/retomar não duplica a bronze
  (unique (origem, tabela, id, hash)) e a silver/ouro são reconstruídas a partir da bronze (idempotentes).
- Roda em background; uma carga por conector por vez (advisory lock de sessão, o mesmo da amostra) -> 409.
- Sem leitura do disco (srvdisk) a carga não inicia nem continua (fail-closed, RS3/RS4/RS5).
- Cancelar para no próximo lote sem apagar o que já entrou; disco > RECURSOS_LIMITE_DISCO recusa o início (409) e disco
  sozinha acima de RECURSOS_LIMITE_PAUSA (retomável). Nada é apagado; o checkpoint só volta a 0 quando um ciclo completo termina.
- CC7: etapas Lendo da origem -> Tratando (prata) -> Unificando cidadãos (ouro) -> Concluída, com contador da etapa e
  sinal de vida (atualizado_em). Na prata/ouro o sinal de vida é gravado numa conexão separada (a transação da
  reconstrução fica aberta até o fim). Execução em_andamento sem processo vivo (trava livre) vira "interrompida" e
  pode retomar só prata e ouro a partir da bronze, sem reler a origem.
- Card final: lidos, gravados, bronze, prata, pendências e reconciliação bronze x COUNT(*) da origem.
"""
import logging
import threading
import time
import zlib
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from app.bronze.ingestao import ambiente_da_origem, ingere
from app.connectors.sqlserver.politicas import politica
from app.core import recursos
from app.core.audit import audita
from app.core.config import get_settings
from app.core.db import SessionLocal, get_engine
from app.gold import visao
from app.ingestion.mapeamentos import MAPEAMENTOS, keyset_de
from app.models.camadas import CorrelacaoPendente, RegistroBronze, Vinculo
from app.models.controle import CheckpointCarga, Execucao, Log
from app.services import carga_conector as cc
from app.services import tabelas_vazias
from app.services.diagnostico import linha_json
from app.silver import processamento

TIPO = "carga_completa_conector"
MODOS = ("completa", "incremental", "historica")
MSG_CAMADAS_MANTIDAS = "Nada mudou nas entradas da prata e do ouro: reconstrução pulada (resultado idêntico)."
CONECTORES_COMPLETA = ("saude", "cemiterio", "iptu", "divida", "financeiro", "sil", "senior", "eddydata")
NOMES = {"saude": "Saúde", "cemiterio": "Cemitério", "iptu": "IPTU", "divida": "Dívida ativa", "financeiro": "Financeiro",
         "sil": "API SIL", "senior": "Senior", "eddydata": "Eddydata"}


SEM_AMOSTRA = "Rode a amostra acima e aprove o resultado para liberar a carga completa."
AMOSTRA_PENDENTE = "Confira o resultado e clique em Aprovar amostra para liberar a carga completa."
# PR-A (CT2/CT3): a amostra disparada a partir desta versão grava aprovacao="manual" na auditoria de início e só
# libera a carga completa depois de "Aprovar amostra". Amostra concluída antes (sem a marca) segue valendo (CT3).
ACAO_INICIO = ("amostra_conector_iniciada", "amostra_sil_iniciada")
ACAO_APROVADA = "amostra_aprovada"
ETAPAS = ("leitura", "prata", "ouro", "concluida")
NOME_ETAPA = {"leitura": "Lendo da origem", "prata": "Tratando (prata)", "ouro": "Unificando cidadãos (ouro)",
              "concluida": "Concluída"}
STATUS_TEXTO = {"em_andamento": "Em andamento · Carga completa", "sucesso": "Concluída · Carga completa",
                "falha": "Falhou · Carga completa", "pausada": "Pausada · Carga completa",
                "cancelada": "Cancelada · Carga completa", "interrompida": "Carga interrompida"}
INTERROMPIDA = ("Carga interrompida: o servidor parou durante a carga. A bronze foi mantida; "
                "retome a prata e o ouro (sem reler a origem) ou inicie a carga de novo.")
log = logging.getLogger("sigpmf.carga_completa")


def sinal_de_vida(ex_id: int, etapa: str, processadas: int | None, total: int | None) -> None:
    """Grava etapa/contador/atualizado_em numa conexão SEPARADA (commit próprio): visível durante a reconstrução,
    cuja transação só confirma no fim."""
    with get_engine().begin() as c:
        c.execute(update(Execucao).where(Execucao.id == ex_id).values(
            etapa=etapa, processadas_etapa=processadas, total_etapa=total, atualizado_em=datetime.now(UTC),
            ultimo_sinal_em=datetime.now(UTC),
            **({"subetapa_contador": processadas, "subetapa_total": total} if etapa == "leitura" else {})))


def _pulso_leitura(ex_id: int):
    """D1: Pulso (sinal de vida a cada 30 s) durante toda a leitura da origem; encerrado no finally do chamador."""
    from app.services import subetapa as sub
    p = sub.Pulso(ex_id)
    p.__enter__()
    return p


def _subetapa_leitura(ex_id: int, tabela: str, lidas: int | None, total: int | None) -> None:
    """CT16: subetapa da leitura em texto (só o nome da tabela) com o contador da tabela atual; nunca derruba a carga."""
    from app.services import subetapa as sub
    try:
        sub.marca(ex_id, "leitura", f"Leitura: lendo {tabela} na origem", lidas, total)
    except Exception:  # noqa: BLE001
        log.warning("subetapa da leitura não gravada (execução %s)", ex_id)


class PrataInconsistente(RuntimeError):
    """CC11: a prata gravada não bate com as chaves distintas esperadas; o ouro não roda."""


def confere_prata(db: Session) -> None:
    """CC11: linhas gravadas na prata == chaves distintas (sem duplicar por join/reprocesso). Só contagens."""
    from app.models.camadas import CorrelacaoPendente as CP
    problemas = []
    for rotulo, m in (("vínculos", Vinculo), ("pendências", CP)):
        linhas = int(db.scalar(select(func.count()).select_from(m)) or 0)
        chaves = int(db.scalar(select(func.count(func.distinct(func.concat(m.sistema, "|", m.tabela, "|", m.chave_origem))))) or 0)
        if linhas != chaves:
            problemas.append(f"{rotulo}: {linhas} linhas para {chaves} chaves distintas")
    if problemas:
        raise PrataInconsistente("prata não bate com as chaves distintas (" + "; ".join(problemas)
                                 + "); o ouro não foi gerado")


class ChaveInvalida(RuntimeError):
    """Tabela cuja chave não serve para keyset (repetida ou com NULL na origem)."""


class CheckpointIncompativel(RuntimeError):
    """Cursor gravado noutra ordem ou sem a versão da PK. O valor não é reutilizado."""


def problema_chave(tabela: str, ordem_: tuple[str, ...], v: dict) -> str | None:
    """CC9: chave nula vai para a quarentena; a carga só para se os nulos passarem de SIGPMF_CARGA_NULOS_LIMITE_PCT
    (padrão 1%) E de SIGPMF_CARGA_NULOS_LIMITE_MIN linhas (padrão 10). Tabela pequena com poucas nulas não bloqueia,
    mas 100% de nulos (total > 0) sempre bloqueia. Tabela provada pelo catálogo da PK não passa por COUNT/DISTINCT."""
    if v.get("por_catalogo"):
        if v.get("pk_ok") and v.get("nulos") == 0:
            return None
        return v.get("motivo") or (f"Tabela {tabela}: o catálogo não confirmou a PK ({', '.join(ordem_)}).")
    chave = ", ".join(ordem_)
    s = get_settings()
    limite, minimo = s.carga_nulos_limite_pct, s.carga_nulos_limite_min
    nulos, total = v["nulos"], v["total"]
    if total is None:  # origem sem contagem (API SIL): a chave é a da própria API, única e nunca nula
        return None
    if nulos:
        pct = 100.0 * nulos / total if total else 100.0
        if total > 0 and nulos >= total:  # ressalva do Tester no #17: tabela inteira com chave nula sempre para
            return (f"Tabela {tabela}: todas as {total} linha(s) têm chave ({chave}) nula na origem (100%); "
                    "nada poderia ir para a bronze, então a carga completa para mesmo abaixo do mínimo de "
                    f"{minimo} linha(s). Corrigir na origem (DBA) ou rever a chave do mapeamento.")
        if pct > limite and nulos > minimo:
            return (f"Tabela {tabela}: {nulos} linha(s) com chave ({chave}) nula na origem ({pct:.2f}% de {total}); "
                    f"acima do limite de {limite:g}% e do mínimo de {minimo} linha(s), a carga completa para. "
                    "Corrigir na origem (DBA) ou ajustar SIGPMF_CARGA_NULOS_LIMITE_PCT/SIGPMF_CARGA_NULOS_LIMITE_MIN.")
    if v["distintas"] != v["total"] - v["nulos"]:
        return (f"Tabela {tabela}: chave ({chave}) não é única na origem ({v['total']} linhas, {v['distintas']} chaves "
                "distintas); a carga completa exige chave única.")
    return None


def verificar_chaves(leitor, conn, sistema: str, pol, detalhe: bool = False) -> dict:
    """Antes de qualquer leitura: COUNT(*) x COUNT(DISTINCT chave) e NULLs, pelo guard. Recusa a tabela inválida."""
    totais, det = {}, {}
    for t in cc.tabelas_do_conector(sistema):
        o = ordem(sistema, t)
        v = leitor.verificar_chave(conn, t, pol, o)
        erro = problema_chave(t, o, v)
        if erro:
            raise ChaveInvalida(erro)
        totais[t], det[t] = v["total"], v
    return det if detalhe else totais


MOTIVO_CHAVE_NULA = "chave_nula"


def _quarentena(db: Session, ex: Execucao, sistema: str, tabela: str, linhas: list[dict], ord_: tuple[str, ...]) -> int:
    """CC9: linhas com chave nula entram na bronze marcadas (quarentena), com os campos nulos; id = hash da linha
    + ordinal da ocorrência (nenhum valor da linha no id; duplicatas idênticas não colapsam). Idempotente: a mesma linha não duplica. Prata e ouro ignoram."""
    from sqlalchemy.dialects.postgresql import insert

    from app.bronze.ingestao import hash_registro
    vals, vistas = {}, defaultdict(int)
    for r in linhas:
        h = hash_registro(r)
        vistas[h] += 1  # linhas idênticas: uma entrada por ocorrência (ordinal), estável entre reexecuções
        k = f"{MOTIVO_CHAVE_NULA}:{h[:32]}:{vistas[h]}"
        vals[k] = {"sistema_origem": sistema, "tabela": tabela, "id_origem": k, "dados": r,
                   "hash": h, "execucao_id": ex.id, "quarentena": MOTIVO_CHAVE_NULA,
                   "quarentena_campos": [c for c in ord_ if r.get(c) is None]}
    if not vals:
        return 0
    db.execute(insert(RegistroBronze).values(list(vals.values())).on_conflict_do_nothing(
        index_elements=["sistema_origem", "tabela", "id_origem", "hash"]))
    db.add(Log(execucao_id=ex.id, nivel="WARN", mensagem=f"{sistema}.{tabela}: {len(linhas)} linha(s) em quarentena "
                                                         f"(chave nula: {sorted({c for v in vals.values() for c in v['quarentena_campos']})})"))
    return len(linhas)


def separa_pulos_sil(brutas: list) -> tuple[list, list[dict]]:
    """Linhas marcadas pelo conector SIL como Sequencia pulada (200 inesperado) saem da bronze e vão à quarentena."""
    from app.connectors.sil.conector import CHAVE_PULO
    boas, pulos = [], []
    for r in brutas:
        if isinstance(r, dict) and CHAVE_PULO in r:
            pulos.append(r[CHAVE_PULO])
        else:
            boas.append(r)
    return boas, pulos


def quarentena_pulos_sil(db: Session, ex: Execucao, sistema: str, tabela: str, pulos: list[dict]) -> int:
    """TL 30/10: cada Sequencia pulada vira uma linha de quarentena com Sequencia, status, tipo_json e NOMES das
    chaves de topo (nenhum valor). Idempotente por Sequencia; mesma transação do lote e do checkpoint."""
    from sqlalchemy.dialects.postgresql import insert

    from app.bronze.ingestao import hash_registro
    from app.connectors.sil.conector import MOTIVO_PULO
    if not pulos:
        return 0
    vals = []
    for p in pulos:
        dados = {"Sequencia": int(p["sequencia"]), "status": p.get("status"), "tipo_json": p.get("tipo_json"),
                 "chaves": list(p.get("chaves") or [])}
        vals.append({"sistema_origem": sistema, "tabela": tabela, "id_origem": f"{MOTIVO_PULO}:{dados['Sequencia']}",
                     "dados": dados, "hash": hash_registro(dados), "execucao_id": ex.id, "quarentena": MOTIVO_PULO,
                     "quarentena_campos": dados["chaves"]})
        db.add(Log(execucao_id=ex.id, nivel="WARN", mensagem=(
            f"{sistema}.{tabela}: Sequencia={dados['Sequencia']} pulada para a quarentena (resposta inesperada da "
            f"API: status={dados['status']} tipo_json={dados['tipo_json']} chaves={dados['chaves']})")))
    # M1: a identidade é SÓ a Sequencia (id_origem). Se ela já está na quarentena (mesmo com outro formato de
    # resposta, logo outro hash), atualiza a linha existente em vez de criar outra: o contador não dobra.
    existentes = {r.id_origem: r for r in db.scalars(select(RegistroBronze).where(
        RegistroBronze.sistema_origem == sistema, RegistroBronze.tabela == tabela,
        RegistroBronze.id_origem.in_([v["id_origem"] for v in vals])))}
    novos = []
    for v in {v["id_origem"]: v for v in vals}.values():
        r = existentes.get(v["id_origem"])
        if r is None:
            novos.append(v)
        else:
            r.dados, r.hash, r.execucao_id = v["dados"], v["hash"], v["execucao_id"]
            r.quarentena, r.quarentena_campos = v["quarentena"], v["quarentena_campos"]
    if novos:
        db.execute(insert(RegistroBronze).values(novos).on_conflict_do_nothing(
            index_elements=["sistema_origem", "tabela", "id_origem", "hash"]))
    return len(pulos)


class Bloqueado(RuntimeError):
    """Carga completa não liberada (motivo é seguro para a UI)."""


PAUSADA_NA_AGENDA = "Fonte pausada na agenda. Reative antes de rodar a carga completa."
PAUSADA_NA_AGENDA_AMOSTRA = "Fonte pausada na agenda. Reative antes de rodar a amostra."


def motivo_pausada_agenda(db: Session, conector: str, acao: str = "completa") -> str | None:
    """CT26 v2: item da agenda com ativo=false bloqueia a carga completa e toda rota de amostra (pedir, aprovar,
    rodar). Só lê a agenda: nada é criado e `forcar` não muda. Sem item na agenda, nada muda."""
    from app.models.controle import Agendamento
    ativo = db.scalar(select(Agendamento.ativo).where(Agendamento.conector == conector))
    if ativo is not False:
        return None
    return PAUSADA_NA_AGENDA_AMOSTRA if acao == "amostra" else PAUSADA_NA_AGENDA


def _sistema(conector: str) -> str:
    if conector not in cc.CONECTORES:
        raise cc.ConectorDesconhecido(conector)
    return cc.CONECTORES[conector][0]


def _chave_lock(sistema: str) -> int:
    return zlib.crc32(f"amostra:{sistema}".encode())  # mesma trava da amostra: nunca amostra e completa juntas


def ordem(sistema: str, tabela: str) -> tuple[str, ...]:
    """Ordem do keyset. Na conta corrente é a PK clustered; nas demais tabelas, a chave da bronze."""
    spec = keyset_de(sistema, tabela)
    if spec and spec.get("ordem"):
        return tuple(spec["ordem"])
    ch = MAPEAMENTOS[(sistema, tabela)]["chave"]
    return tuple(ch) if isinstance(ch, tuple) else (ch,)


def _do_ambiente(sistema: str):
    """A1: checkpoint é por (sistema, tabela, ambiente); só o do ambiente em uso é lido/gravado."""
    return CheckpointCarga.ambiente == ambiente_da_origem(sistema)


def bronze_do_sistema(db: Session, sistema: str) -> int:
    """M1: só linhas do ambiente em uso contam (na oficial: só 'producao'; bronze da homologação não libera)."""
    return int(db.scalar(select(func.count()).select_from(RegistroBronze)
                         .where(RegistroBronze.sistema_origem == sistema,
                                RegistroBronze.ambiente_origem == ambiente_da_origem(sistema))) or 0)


def tem_bronze(db: Session, sistema: str) -> bool:
    """Mesmo critério de bronze_do_sistema(...) > 0, mas com EXISTS (para no 1º registro; não conta milhões)."""
    return bool(db.scalar(select(select(RegistroBronze.id).where(
        RegistroBronze.sistema_origem == sistema,
        RegistroBronze.ambiente_origem == ambiente_da_origem(sistema)).limit(1).exists())))


def _ambiente_da_amostra(db: Session, ex: Execucao) -> str:
    """M1: 'sandbox' se a execução registrou 'ambiente=sandbox' (mensagem/log) ou é uma das amostras da homologação
    já conhecidas (25/31, ver 0020); senão 'producao'."""
    from app.services.marca_sandbox_sil import EXECUCOES
    if ex.id in EXECUCOES or "ambiente=sandbox " in (ex.mensagem or ""):
        return "sandbox"
    n = db.scalar(select(func.count()).select_from(Log).where(
        Log.execucao_id == ex.id, Log.mensagem.contains("ambiente=sandbox ")))
    return "sandbox" if n else "producao"


def _amostra_no_ambiente(db: Session, ex: Execucao) -> bool:
    """M1: amostra da SIL só libera a carga do mesmo ambiente (na oficial: só amostra feita na oficial)."""
    return ex.sistema != "SIL" or _ambiente_da_amostra(db, ex) == ambiente_da_origem("SIL")


# A amostra da SIL disparada pela tela (amostra_sil -> sil/carga.py) grava o tipo "enriquecimento_sil".
# Ela vale como amostra SÓ para o conector "sil" (o filtro por sistema="SIL" também garante isso).
TIPOS_AMOSTRA_EXTRA = {"sil": ("enriquecimento_sil",)}


def motivo_bloqueio(db: Session, conector: str) -> str | None:
    """CC1: None = liberada. Senão, o motivo exibido no botão desabilitado."""
    if conector not in CONECTORES_COMPLETA:
        return "Carga completa ainda não disponível para este conector"
    sistema = _sistema(conector)
    a = ultima_amostra(db, conector)
    if a is None:
        return SEM_AMOSTRA
    if a.status not in ("sucesso", "sem_novidades") or not tem_bronze(db, sistema):
        return SEM_AMOSTRA
    if not amostra_aprovada(db, a):
        return AMOSTRA_PENDENTE
    return None


def ultima_amostra(db: Session, conector: str) -> Execucao | None:
    """Última amostra concluída do conector no ambiente em uso (órfã em andamento/interrompida não conta, CC12)."""
    if conector not in cc.CONECTORES:
        return None
    sistema = cc.CONECTORES[conector][0]
    tipos = cc.TIPOS_AMOSTRA + (TIPOS_AMOSTRA_EXTRA.get(conector, ()))
    q = (select(Execucao).where(Execucao.tipo.in_(tipos), Execucao.sistema == sistema,
                                Execucao.status.not_in(("em_andamento", "interrompida"))).order_by(Execucao.id.desc()))
    return next((e for e in db.scalars(q.limit(50)) if _amostra_no_ambiente(db, e)), None)


def _auditoria(db: Session, acao: str | tuple[str, ...], ex: Execucao):
    from app.models.controle import Auditoria
    acoes = (acao,) if isinstance(acao, str) else acao
    return db.scalars(select(Auditoria).where(Auditoria.acao.in_(acoes), Auditoria.alvo == f"execucao:{ex.id}")
                      .order_by(Auditoria.id.desc()).limit(1)).first()


def exige_aprovacao(db: Session, ex: Execucao) -> bool:
    ini = _auditoria(db, ACAO_INICIO, ex)
    return ini is not None and (ini.detalhe or {}).get("aprovacao") == "manual"


def amostra_aprovada(db: Session, ex: Execucao) -> bool:
    """CT2/CT3: aprovada se teve "Aprovar amostra" ou se é de antes da aprovação manual (registro sem a marca)."""
    if ex.status not in ("sucesso", "sem_novidades"):
        return False
    return not exige_aprovacao(db, ex) or _auditoria(db, ACAO_APROVADA, ex) is not None


def resumo_amostra(db: Session, conector: str) -> dict | None:
    """Resultado da última amostra para o card (UXA3): só contagens e motivo público, sem dado pessoal."""
    a = ultima_amostra(db, conector)
    if a is None:
        return None
    return {"id": a.id, "status": a.status, "finalizado_em": a.finalizado_em, "lidos": a.lidos,
            "gravados": (a.novos or 0) + (a.atualizados or 0), "com_erro": a.ignorados or 0,
            "motivo": (a.erro_publico() or {}).get("motivo") if a.status == "falha" else None,
            "aprovada": amostra_aprovada(db, a)}


class AprovacaoRecusada(RuntimeError):
    pass


def aprovar_amostra(db: Session, usuario: str, conector: str, eid: int, ip: str | None) -> dict:
    """CT2/CT4: só a última amostra concluída com sucesso do conector; auditado com quem, quando (criado_em) e SHA."""
    import os
    a = ultima_amostra(db, conector)
    if a is None or a.id != eid:
        raise AprovacaoRecusada("Só dá para aprovar a última amostra desta fonte. Rode a amostra de novo.")
    if a.status not in ("sucesso", "sem_novidades"):
        raise AprovacaoRecusada("A amostra falhou e não pode ser aprovada. Corrija e rode de novo.")
    if not amostra_aprovada(db, a):
        sha = os.environ.get("RAILWAY_GIT_COMMIT_SHA") or os.environ.get("SOURCE_COMMIT") or os.environ.get("GIT_SHA") or "-"
        audita(db, usuario, ACAO_APROVADA, f"execucao:{a.id}",
               {"conector": conector, "lidos": a.lidos, "com_erro": a.ignorados or 0, "sha": sha}, ip)
    return resumo_amostra(db, conector)


def leitor_padrao(conector: str, db: Session):
    cfg, _ = cc.config_do_conector(conector, db)
    return cc.leitor_de(conector, cfg)


def estimativa(db: Session, conector: str, leitor=None) -> dict:
    """CC2: COUNT(*) por tabela da política (pelo guard), para a confirmação.
    Tabela provada pelo catálogo da PK fica de fora da soma (sem COUNT)."""
    sistema = _sistema(conector)
    bloqueio = mensagem_cursor_bloqueado(db, sistema)
    if bloqueio:
        raise CheckpointIncompativel(bloqueio)
    pol = politica(sistema)
    leitor = leitor or leitor_padrao(conector, db)
    conn = leitor.abrir()
    try:
        tabs = verificar_chaves(leitor, conn, sistema, pol)  # ChaveInvalida -> 409 na rota
    finally:
        conn.close()
    sem = [t for t, v in tabs.items() if v is None and (keyset_de(sistema, t) or {}).get("prova") == "catalogo_pk"]
    out = {"tabelas": tabs, "total": sum(v or 0 for v in tabs.values())}
    if sem:
        out["sem_contagem"] = sem
    return out


def ativa(db: Session, sistema: str) -> Execucao | None:
    return db.scalar(select(Execucao).where(Execucao.tipo == TIPO, Execucao.sistema == sistema,
                                            Execucao.status == "em_andamento").order_by(Execucao.id.desc()).limit(1))


def disparar(ex_id: int, conector: str, trava, somente_camadas: bool = False, parcial: bool = False) -> None:
    """Background (thread daemon). Os testes substituem por execução síncrona com origem sintética."""
    kw = {"somente_camadas": somente_camadas, **({"parcial": True} if parcial else {})}
    threading.Thread(target=rodar, args=(ex_id, conector, trava), kwargs=kw,
                     daemon=True, name=f"carga-completa-{conector}").start()


def pode_retomar_camadas(db: Session, sistema: str) -> bool:
    """Última carga interrompida com a leitura da origem já concluída (todos os checkpoints): só falta prata/ouro."""
    ex = db.scalar(select(Execucao).where(Execucao.tipo == TIPO, Execucao.sistema == sistema)
                   .order_by(Execucao.id.desc()).limit(1))
    if ex is None or ex.status != "interrompida":
        return False
    cps = list(db.scalars(select(CheckpointCarga).where(CheckpointCarga.sistema == sistema, _do_ambiente(sistema))))
    tabs = set(cc.tabelas_do_conector(sistema))
    return bool(cps) and tabs <= {c.tabela for c in cps if c.concluida}


def pode_camadas_parcial(db: Session, sistema: str) -> bool:
    """TL 30/10: leitura parcial (algum checkpoint com concluida=f) e bronze não vazia, sem execução em andamento.
    Libera "camadas da leitura parcial": prata e ouro só do que já está na bronze, sem ler a origem."""
    if not tem_bronze(db, sistema):
        return False
    cps = list(db.scalars(select(CheckpointCarga).where(CheckpointCarga.sistema == sistema, _do_ambiente(sistema))))
    return bool(cps) and any(not c.concluida for c in cps)


def _ate_checkpoint(c: CheckpointCarga) -> int:
    """QA M1: "até N" é a última chave gravada (SIL: Sequencia/CCM) quando é inteira; senão, a posição (linhas)."""
    ch = c.ultima_chave
    if isinstance(ch, list) and len(ch) == 1 and isinstance(ch[0], int) and not isinstance(ch[0], bool):
        return ch[0]
    return c.posicao or 0


def posicao_parcial(db: Session, sistema: str) -> int:
    """Maior "até N" dos checkpoints ainda abertos (texto da execução); nunca altera o checkpoint."""
    return max((_ate_checkpoint(c) for c in db.scalars(select(CheckpointCarga).where(
        CheckpointCarga.sistema == sistema, _do_ambiente(sistema))) if not c.concluida), default=0)


def iniciar_camadas_parcial(db: Session, usuario: str, conector: str) -> Execucao:
    """TL 30/10 (PP1–PP5): prata e ouro sobre a bronze de uma leitura parcial. Não lê a origem, não mexe nos
    checkpoints, termina como 'parcial'. Roda com a agenda desligada; 409 (Conflito) só com outra execução viva."""
    if conector not in CONECTORES_COMPLETA:
        raise Bloqueado("Carga completa ainda não disponível para este conector")
    sistema = _sistema(conector)
    if not pode_camadas_parcial(db, sistema):
        raise Bloqueado("Só dá para processar as camadas de uma leitura parcial com bronze já carregada.")
    disco = recursos.motivo_disco_cheio(exige_leitura=True)
    if disco:
        raise Bloqueado(disco)
    trava = db.get_bind().connect()
    if not trava.execute(text("select pg_try_advisory_lock(:k)"), {"k": _chave_lock(sistema)}).scalar():
        trava.close()
        from app.services import trava as tv
        raise cc.Conflito(tv.conflito(db, sistema, conector, usuario))
    try:
        from app.services import trava as tv
        for velha in tv.em_andamento(db, sistema):
            tv.interromper(db, velha, usuario, "sem processo vivo (trava livre)", automatico=True)
        ex = Execucao(tipo=TIPO, sistema=sistema, status="em_andamento", usuario=usuario, cancelar=False,
                      etapa="prata", atualizado_em=datetime.now(UTC), modo=None)
        db.add(ex)
        db.commit()
    except Exception:
        _solta(trava, sistema)
        raise
    disparar(ex.id, conector, trava, somente_camadas=True, parcial=True)
    return ex


def _trava_livre(db: Session, sistema: str) -> bool:
    """True se ninguém segura a trava do conector (nenhum processo vivo rodando a carga)."""
    with db.get_bind().connect() as c:
        livre = bool(c.execute(text("select pg_try_advisory_lock(:k)"), {"k": _chave_lock(sistema)}).scalar())
        if livre:
            c.execute(text("select pg_advisory_unlock(:k)"), {"k": _chave_lock(sistema)})
        c.commit()
    return livre


def _marca_interrompida(db: Session, ex: Execucao) -> None:
    ex.status, ex.mensagem, ex.finalizado_em, ex.tabela_atual = "interrompida", INTERROMPIDA, datetime.now(UTC), None
    db.add(Log(execucao_id=ex.id, nivel="WARN", mensagem=f"{INTERROMPIDA} (etapa: {ex.etapa or 'leitura'})"))


PAUSADA_ORFA = "Carga pausada ({motivo}). Ao continuar, ela segue de onde parou pelos checkpoints."


def marca_orfa(ex: Execucao, motivo: str) -> str:
    """CC12 (TL/Designer): completa sem processo vivo. Leitura incompleta -> 'pausada' (continua pelos checkpoints,
    "Continuar carga completa"); leitura concluída (prata/ouro) -> 'interrompida' ("Retomar prata e ouro").
    Não grava log/auditoria (quem chama grava). Devolve o texto do log."""
    agora = datetime.now(UTC)
    if ex.etapa in ("prata", "ouro"):
        ex.status, ex.mensagem, ex.finalizado_em, ex.tabela_atual = "interrompida", INTERROMPIDA, agora, None
        return f"{INTERROMPIDA} (etapa: {ex.etapa}; {motivo})"
    ex.status, ex.pausa_motivo, ex.finalizado_em, ex.tabela_atual = "pausada", PAUSADA_ORFA.format(motivo=motivo), agora, None
    return f"Carga completa pausada: {motivo}. A bronze e os checkpoints foram mantidos."


def _interrompe_orfa(db: Session, ex: Execucao, usuario: str, motivo: str) -> None:
    """CC12: execução sem processo vivo (auditado): amostra interrompida; completa pausada/interrompida (marca_orfa)."""
    from app.services import trava as tv
    tv.interromper(db, ex, usuario, motivo, automatico=True)


def interromper_orfas(db: Session) -> int:
    """Startup (CC7/CC12): toda amostra ou carga completa em_andamento sem processo vivo (trava livre) vira
    'interrompida', auditado. A bronze e os checkpoints ficam."""
    from app.services import trava as tv
    n = 0
    from app.services.carga_gestaoescolar import TIPO_COMPLETA as TIPO_EDUCACAO  # trava própria (mesma chave)
    tipos = (*tv.TIPOS_CARGA, TIPO_EDUCACAO)
    for ex in list(db.scalars(select(Execucao).where(Execucao.tipo.in_(tipos), Execucao.status == "em_andamento"))):
        if ex.sistema and _trava_livre(db, ex.sistema):
            _interrompe_orfa(db, ex, "sistema", "reinício do servidor")
            n += 1
    db.commit()
    if n:
        log.warning("%d execução(ões) em andamento sem processo vivo marcadas como interrompidas", n)
    return n


def iniciar(db: Session, usuario: str, conector: str, somente_camadas: bool = False, modo: str = "completa") -> Execucao:
    """IN2: modo 'completa' relê a origem inteira (keyset + checkpoint); 'incremental' só o alterado desde a marca d'água."""
    if modo not in MODOS:
        raise ValueError(f"Modo de carga inválido: {modo!r}")
    if modo == "historica" and conector != "divida":
        raise Bloqueado("A carga histórica por fatia existe só para a dívida.")
    sistema = _sistema(conector)
    if not somente_camadas and modo == "completa":
        bloqueio = mensagem_cursor_bloqueado(db, sistema)
        if bloqueio:
            raise Bloqueado(bloqueio)
    motivo = motivo_bloqueio(db, conector)
    if motivo:
        raise Bloqueado(motivo)
    if somente_camadas and not pode_retomar_camadas(db, sistema):
        raise Bloqueado("Só dá para retomar prata e ouro de uma carga interrompida com a leitura da origem concluída.")
    disco = recursos.motivo_disco_cheio(exige_leitura=True)
    if disco:
        raise Bloqueado(disco)
    # Trava de sessão numa conexão dedicada que acompanha a carga até o fim (passa para o background).
    trava = db.get_bind().connect()
    if not trava.execute(text("select pg_try_advisory_lock(:k)"), {"k": _chave_lock(sistema)}).scalar():
        trava.close()
        from app.services import trava as tv
        raise cc.Conflito(tv.conflito(db, sistema, conector, usuario))
    try:
        from app.services import trava as tv
        for velha in tv.em_andamento(db, sistema):  # temos a trava: ninguém roda; sobrou de um reinício
            # completa -> 'pausada' (retomável do checkpoint, como antes); amostra -> 'interrompida'. Auditado.
            tv.interromper(db, velha, usuario, "sem processo vivo (trava livre)", automatico=True)
        ex = Execucao(tipo=TIPO, sistema=sistema, status="em_andamento", usuario=usuario, cancelar=False,
                      etapa="prata" if somente_camadas else "leitura", atualizado_em=datetime.now(UTC),
                      modo=None if somente_camadas else modo)
        if somente_camadas:  # leitura já concluída: total/contagens vêm da bronze, a origem não é lida
            ex.total_origem = sum(c.total_origem or 0 for c in db.scalars(
                select(CheckpointCarga).where(CheckpointCarga.sistema == sistema, _do_ambiente(sistema))))
        db.add(ex)
        db.commit()
    except Exception:
        _solta(trava, sistema)
        raise
    if somente_camadas:
        disparar(ex.id, conector, trava, somente_camadas=True)
    else:
        disparar(ex.id, conector, trava)
    return ex


def _solta(trava, sistema: str) -> None:
    try:
        trava.execute(text("select pg_advisory_unlock(:k)"), {"k": _chave_lock(sistema)})
        trava.commit()
    finally:
        trava.close()


def cancelar(db: Session, conector: str) -> Execucao | None:
    ex = ativa(db, _sistema(conector))
    if ex is not None:
        ex.cancelar = True
        db.commit()
    return ex


def _checkpoints(db: Session, sistema: str, tabelas: list[str], ex_id: int | None = None) -> dict[str, CheckpointCarga]:
    cps = {c.tabela: c for c in db.scalars(select(CheckpointCarga).where(CheckpointCarga.sistema == sistema, _do_ambiente(sistema)))}
    for t in tabelas:
        if t not in cps:
            cps[t] = CheckpointCarga(sistema=sistema, tabela=t, ambiente=ambiente_da_origem(sistema), posicao=0,
                                     concluida=False)
            db.add(cps[t])
    cps = {t: cps[t] for t in tabelas}
    if cps and all(c.concluida for c in cps.values()):  # ciclo anterior completo: novo ciclo desde o início
        for c in cps.values():
            if ex_id and c.ultima_chave is not None and _cursor_recusado(sistema, c.tabela, c.ultima_chave):
                _log_duravel(ex_id, "INFO",
                             f"{sistema}.{c.tabela}: ciclo encerrado; checkpoint de ordem antiga descartado "
                             "porque a leitura recomeça do início. A tupla não foi usada como cursor.")
            c.posicao, c.concluida, c.ultima_chave = 0, False, None
    db.flush()
    return cps


STATUS_PARCIAL = "parcial"


def _parcial(conn) -> dict | None:
    """Leitor com teto de lotes (API SIL): {"parcial": True, "lotes_lidos": n, "ha_mais": True} quando parou no teto e a
    origem ainda tem dados; None nos demais leitores e quando a origem acabou."""
    f = getattr(conn, "parcial", None)
    return f() if callable(f) else None


def _finaliza_parcial(db: Session, ex: Execucao, conector: str, parcial: dict, t_leitura: float) -> None:
    """Execução PARCIAL (teto de lotes): não é carga completa. Checkpoint fica aberto (a próxima execução continua do
    último CCM), não há reconciliação, prata/ouro NÃO são reconstruídas e camadas_estado não muda. A agenda não
    marca ultima_completa_em nem a assinatura (status != sucesso)."""
    ex.tabela_atual = None
    _fim_etapa(db, ex, "leitura", t_leitura, {"lidos": ex.lidos, "novos": ex.novos, **parcial})
    ex.etapa, ex.atualizado_em = "concluida", datetime.now(UTC)
    motivo = (f"interrompida: página anômala da API ({parcial['alerta']['motivo']}: "
              f"{parcial['alerta']['ccms_distintos']} CCM distinto(s) em {parcial['alerta']['itens']} itens)"
              if parcial.get("alerta") else "teto SIL_MAX_LOTES_POR_EXECUCAO")
    _finaliza(db, ex, STATUS_PARCIAL,
              f"parcial: {parcial['lotes_lidos']} lote(s) lido(s), há mais na origem de {NOMES.get(conector, conector)} "
              f"({motivo}). lidos={ex.lidos} novos={ex.novos} atualizados={ex.atualizados}. "
              "Não é carga completa: prata e ouro não foram reconstruídas; a próxima execução continua de onde parou.",
              extra=parcial)


def _finaliza(db: Session, ex: Execucao, status: str, mensagem: str, extra: dict | None = None) -> None:
    ex.status, ex.mensagem, ex.finalizado_em = status, mensagem, datetime.now(UTC)
    nivel = "ERROR" if status == "falha" else "WARN" if status in ("pausada", "cancelada", STATUS_PARCIAL) else "INFO"
    db.add(Log(execucao_id=ex.id, nivel=nivel, mensagem=mensagem))
    db.commit()
    audita(db, ex.usuario, "carga_completa_finalizada", f"execucao:{ex.id}",
           {"resultado": status, "lidas": ex.lidos, "gravadas": ex.novos + ex.atualizados, "ignoradas": ex.ignorados,
            "total_origem": ex.total_origem, **_origem_sil(ex), **(extra or {})})


def _registra_erro_sil(db: Session, ex: Execucao, exc: BaseException) -> None:
    """ErroSil encerrando a carga: WARNING no stdout e linha em controle.logs com classe, status HTTP, tentativa e
    Sequencia. Nunca CCM/CNPJ, query, URL, token ou corpo."""
    from app.connectors.sil.cliente import ErroSil, descreve_erro_sil
    if not isinstance(exc, ErroSil):
        return
    det = descreve_erro_sil(exc)
    log.warning("SIL: execução %s encerrada por ErroSil: %s", ex.id, det)
    db.add(Log(execucao_id=ex.id, nivel="WARN", mensagem=f"Detalhe do erro da API SIL: {det}"))


def _origem_sil(ex: Execucao) -> dict:
    if ex.sistema != "SIL":
        return {}
    from app.connectors.sil.config import ConfigSil
    return ConfigSil.do_ambiente().origem_publica()


def rodar(ex_id: int, conector: str, trava, leitor=None, db: Session | None = None, somente_camadas: bool = False,
          parcial: bool = False, agora: datetime | None = None) -> None:
    sistema = _sistema(conector)
    proprio = db is None
    db = db or SessionLocal()
    try:
        ex = db.get(Execucao, ex_id)
        try:
            if somente_camadas and parcial:  # TL 30/10: camadas da leitura parcial, origem não é lida
                ate = posicao_parcial(db, sistema)
                db.add(Log(execucao_id=ex.id, nivel="INFO", mensagem=f"Camadas sobre leitura parcial (até {ate}) de "
                                                                      f"{conector}: prata e ouro a partir da bronze, "
                                                                      "sem ler a origem"))
                db.commit()
                _camadas(db, ex, conector, sistema, pode_pular=False, parcial_ate=ate)
            elif somente_camadas:  # retomada: nenhum conector é criado nem lido
                db.add(Log(execucao_id=ex.id, nivel="INFO", mensagem=f"Retomando prata e ouro de {conector} a partir "
                                                                      "da bronze (sem reler a origem)"))
                db.commit()
                _camadas(db, ex, conector, sistema, pode_pular=False)  # pedido explícito: sempre reconstrói
            elif ex.modo == "historica":
                from app.services import carga_divida_cc as dcc
                dcc.executa(db, ex, conector, sistema, leitor or leitor_padrao(conector, db), agora)
            elif ex.modo == "incremental":
                if conector in cc.CONECTORES_API:
                    db.add(Log(execucao_id=ex.id, nivel="INFO", mensagem=f"Base da API SIL: {cc.base_sil_log()}"))
                    db.commit()
                _executa_incremental(db, ex, conector, sistema, leitor or leitor_padrao(conector, db))
            else:
                if conector in cc.CONECTORES_API:  # TL 29/10: registra a base da SIL usada nesta execução
                    db.add(Log(execucao_id=ex.id, nivel="INFO", mensagem=f"Base da API SIL: {cc.base_sil_log()}"))
                    db.commit()
                _executa(db, ex, conector, sistema, leitor or leitor_padrao(conector, db))
        except Exception as exc:  # noqa: BLE001 - lotes já confirmados ficam; o checkpoint permite retomar
            db.rollback()
            ex = db.get(Execucao, ex_id)
            ex.status = "falha"
            ex.registra_erro(exc)
            ex.tabela_atual = None
            _registra_erro_sil(db, ex, exc)
            motivo = str(exc) if isinstance(exc, ChaveInvalida | PrataInconsistente | CheckpointIncompativel) else ex.erro_publico()["motivo"]
            _finaliza(db, ex, "falha", f"Falha na carga completa de {NOMES.get(conector, conector)}: {motivo}. "
                                       "O que já entrou foi mantido; use Tentar de novo para retomar.")
    finally:
        if proprio:
            db.close()
        if trava is not None:
            _solta(trava, sistema)


def _executa(db: Session, ex: Execucao, conector: str, sistema: str, leitor) -> None:
    s = get_settings()
    pol = politica(sistema)
    tabelas = cc.tabelas_do_conector(sistema)
    cc._garante_catalogo(db, sistema, tabelas)
    cps = _checkpoints(db, sistema, tabelas, ex.id)
    db.commit()
    _registra_origem(ex.id, conector, db, sistema, tabelas, "completa")
    for t, cp in cps.items():
        abre_cursor(sistema, t, cp.ultima_chave)  # ordem antiga: recusa antes de abrir a origem
    conn = leitor.abrir()
    pulso = _pulso_leitura(ex.id)  # D1: sinal a cada 30 s mesmo com a origem lenta
    puladas: list[tuple[str, str]] = []
    try:
        det = verificar_chaves(leitor, conn, sistema, pol, detalhe=True)  # repetida/NULL acima do limite: falha
        for t, cp in cps.items():
            cp.total_origem = det[t]["total"]
        # Tabela sem COUNT (PK no catálogo) deixa o total da execução vazio: 0 pareceria perda.
        if any((keyset_de(sistema, t) or {}).get("prova") == "catalogo_pk" for t in cps):
            ex.total_origem = None
        else:
            ex.total_origem = sum(c.total_origem or 0 for c in cps.values())
        retoma = sum(c.posicao for c in cps.values())
        origem_txt = ("total da origem não contado (PK conferida no catálogo)" if ex.total_origem is None
                      else f"{ex.total_origem} linhas na origem")
        db.add(Log(execucao_id=ex.id, nivel="INFO", mensagem=(
            f"Carga completa de {conector}: {origem_txt}, lote={s.carga_lote}, "
            f"pausa={s.carga_pausa_ms}ms" + (f", retomando do checkpoint ({retoma} já gravadas)" if retoma else ""))))
        db.add(Log(execucao_id=ex.id, nivel="INFO", mensagem=f"Etapa {NOME_ETAPA['leitura']}: início ({origem_txt})"))
        ex.etapa, ex.processadas_etapa, ex.total_etapa, ex.atualizado_em = "leitura", retoma, ex.total_origem, datetime.now(UTC)
        t_leitura = time.monotonic()
        db.commit()
        for t, cp in cps.items():
            if cp.concluida:
                continue
            motivo = cc.recurso_ignorado(leitor, t)
            if motivo:
                puladas.append((t, motivo))
                log.warning("%s", motivo)
                db.add(Log(execucao_id=ex.id, nivel="WARN", mensagem=motivo))
                cp.concluida = True
                cp.atualizado_em = datetime.now(UTC)
                db.commit()
                continue
            m = MAPEAMENTOS[(sistema, t)]
            cols = pol.colunas_select(t)
            ord_ = ordem(sistema, t)
            cursor = abre_cursor(sistema, t, cp.ultima_chave)
            ex.tabela_atual = t
            if cp.posicao == 0 and det[t]["nulos"]:  # CC9: SELECT separado e limitado das chaves nulas
                q = _quarentena(db, ex, sistema, t, [linha_json(r, cols) for r in
                                                    leitor.ler_nulos(conn, t, pol, ord_, det[t]["nulos"])], ord_)
                cp.posicao += q
                ex.lidos = (ex.lidos or 0) + q
            db.commit()
            while True:
                db.refresh(ex)
                if ex.cancelar:
                    ex.tabela_atual = None
                    return _finaliza(db, ex, "cancelada", f"Carga completa de {NOMES.get(conector, conector)} cancelada. "
                                     "Nada foi apagado; ao iniciar de novo, ela retoma do ponto em que parou.")
                disco = recursos.motivo_disco_cheio(recursos.limite_pausa(), exige_leitura=True)
                if disco:
                    ex.pausa_motivo, ex.tabela_atual = disco, None
                    return _finaliza(db, ex, "pausada", f"Carga completa pausada: {disco}")
                # CC12: sinal de vida a cada lote (conexão separada), antes da leitura que pode demorar na origem
                sinal_de_vida(ex.id, "leitura", sum(c.posicao for c in cps.values()), ex.total_origem)
                _subetapa_leitura(ex.id, t, cp.posicao, cp.total_origem)
                brutas, cursor, persistido = le_proxima_pagina(leitor, conn, sistema, t, pol, cursor, s.carga_lote)
                boas, pulos = separa_pulos_sil(brutas)
                linhas = [linha_json(r, cols) for r in boas]
                if persistido is not None:  # o checkpoint passa da Sequencia pulada (mesma transação da quarentena)
                    cp.ultima_chave = persistido
                    quarentena_pulos_sil(db, ex, sistema, t, pulos)
                if linhas:
                    c = ingere(db, sistema, t, m["chave"], m["campo_incremental"], linhas, ex.id, s.carga_lote,
                               rowversion=m.get("rowversion"), confirmar=False)
                    for k in ("lidos", "novos", "atualizados", "ignorados", "lotes"):
                        setattr(ex, k, (getattr(ex, k) or 0) + c[k])
                cp.posicao += len(linhas)
                cp.execucao_id = ex.id
                cp.atualizado_em = datetime.now(UTC)
                parcial = _parcial(conn)
                # Teto de lotes (SIL_MAX_LOTES_POR_EXECUCAO) com a origem ainda tendo dados: o checkpoint NÃO fecha.
                cp.concluida = parcial is None and len(brutas) < s.carga_lote
                ex.etapa, ex.total_etapa, ex.atualizado_em = "leitura", ex.total_origem, datetime.now(UTC)
                ex.processadas_etapa = sum(c.posicao for c in cps.values())
                db.commit()  # bronze do lote + checkpoint + progresso: tudo ou nada
                if parcial is not None:
                    return _finaliza_parcial(db, ex, conector, parcial, t_leitura)
                if cp.concluida:
                    break
                if s.carga_pausa_ms:
                    time.sleep(s.carga_pausa_ms / 1000)
        _fim_etapa(db, ex, "leitura", t_leitura, {"lidos": ex.lidos, "novos": ex.novos})
        # Tabela que fechou a carga completa com 0 linhas: WARN + código `tabela_vazia` (status continua sucesso)
        avisa_tabelas_vazias(db, ex, sistema, cps, exceto={t for t, _m in puladas})
        db.commit()
    finally:
        pulso.__exit__(None, None, None)
        conn.close()
    _camadas(db, ex, conector, sistema)
    _anexa_puladas(db, ex, puladas)


def avisa_tabelas_vazias(db: Session, ex: Execucao, sistema: str, cps: dict,
                         exceto: set[str] | None = None) -> list[str]:
    """Fim da leitura da carga COMPLETA (todas as fontes deste motor): tabela concluída com 0 linhas -> WARN e código
    `tabela_vazia` na execução. O status final continua `sucesso`. Devolve as tabelas vazias.
    `exceto` são recursos pulados de propósito (defeito da origem), que não são tabela vazia."""
    fora = exceto or set()
    vazias = [t for t, c in cps.items() if t not in fora and c.concluida and not (c.posicao or 0)]
    tabelas_vazias.registra(db, ex, sistema, vazias, nivel="WARN")
    return sorted(vazias)


def _anexa_puladas(db: Session, ex: Execucao, puladas: list[tuple[str, str]]) -> None:
    """O motivo do recurso pulado fica na mensagem da execução que terminou com sucesso."""
    if not puladas or ex.status != "sucesso":
        return
    db.refresh(ex)
    ex.mensagem = cc.anexa_motivos(ex.mensagem or "", [m for _t, m in puladas])
    db.commit()


def _inicio_etapa(db: Session, ex: Execucao, etapa: str, total: int | None) -> float:
    ex.etapa, ex.processadas_etapa, ex.total_etapa, ex.atualizado_em = etapa, 0, total, datetime.now(UTC)
    ex.tabela_atual = None
    db.add(Log(execucao_id=ex.id, nivel="INFO", mensagem=f"Etapa {NOME_ETAPA[etapa]}: início"
                                                          + (f" ({total} registros)" if total is not None else "")))
    db.commit()  # nada de ex pendente na transação da reconstrução: o sinal de vida (outra conexão) não espera trava
    log.info("carga completa %s: etapa %s início", ex.id, etapa)
    return time.monotonic()


def _fim_etapa(db: Session, ex: Execucao, etapa: str, t0: float, res: dict) -> None:
    seg = time.monotonic() - t0
    db.add(Log(execucao_id=ex.id, nivel="INFO", mensagem=f"Etapa {NOME_ETAPA[etapa]}: fim em {seg:.1f}s {res}"))
    log.info("carga completa %s: etapa %s fim em %.1fs", ex.id, etapa, seg)


def _log_duravel(ex_id: int, nivel: str, mensagem: str) -> None:
    """Log numa conexão separada: sobrevive ao rollback da carga."""
    with get_engine().begin() as c:
        c.execute(Log.__table__.insert().values(execucao_id=ex_id, nivel=nivel, mensagem=mensagem))


def _registra_origem(ex_id: int, conector: str, db: Session, sistema: str, tabelas: list[str], modo: str) -> None:
    """Gate 2: banco resolvido (env, catálogo ou fallback) e, na conta corrente, o que a leitura vai consultar."""
    desc = cc.descreve_banco(conector, db)
    if desc:
        _log_duravel(ex_id, desc[0], desc[1])
    s = get_settings()
    for t in tabelas:
        spec = keyset_de(sistema, t)
        if not spec or spec.get("prova") != "catalogo_pk":
            continue
        ident = MAPEAMENTOS[(sistema, t)]["chave"]
        ident_txt = ", ".join(ident if isinstance(ident, tuple) else (ident,))
        if modo == "completa":
            prova = ("Nesta leitura a unicidade e a ausência de NULL vêm do catálogo da PK habilitada "
                     "(sys.indexes, sys.index_columns, sys.columns). ")
        elif modo == "historica":
            prova = ("Nesta carga histórica não há COUNT, DISTINCT nem novo catálogo; "
                     "as páginas seguem a mesma PK dentro da fatia de Data_Movimentacao. ")
        else:
            prova = ("Nesta leitura incremental não há COUNT, DISTINCT nem novo catálogo; "
                     "as páginas seguem a mesma PK a partir da marca d'água. ")
        _log_duravel(
            ex_id, "INFO",
            f"{sistema}.{t}: keyset v{spec['versao']} em {', '.join(spec['ordem'])}. {prova}"
            "Sem COUNT, sem DISTINCT e sem índice novo. "
            f"Login {int(s.sqlserver_timeout)}s e consulta {int(s.sqlserver_consulta_timeout)}s. "
            f"Identidade na bronze: {ident_txt}. Incremental: {MAPEAMENTOS[(sistema, t)].get('campo_incremental')}.")


def _log_separado(ex_id: int, etapa: str, t0: float | None, res: dict | None) -> None:
    """Log de início (t0 None) ou fim de etapa numa conexão separada (commit próprio)."""
    if t0 is None:
        msg = f"Etapa {NOME_ETAPA[etapa]}: início"
    else:
        msg = f"Etapa {NOME_ETAPA[etapa]}: fim em {time.monotonic() - t0:.1f}s {res}"
    with get_engine().begin() as c:
        c.execute(Log.__table__.insert().values(execucao_id=ex_id, nivel="INFO", mensagem=msg))
    log.info("carga completa %s: %s", ex_id, msg)


def _camadas(db: Session, ex: Execucao, conector: str, sistema: str, pode_pular: bool = True,
             parcial_ate: int | None = None) -> None:
    """Prata e ouro a partir da bronze (todos os sistemas, como a amostra). Sinal de vida em conexão separada.
    IN1: se nenhuma entrada mudou desde a última reconstrução (camadas_estado), a reconstrução é pulada (o resultado
    seria idêntico); a reconciliação da carga completa roda do mesmo jeito."""
    from app.services import camadas_estado
    assin = camadas_estado.assinatura(db)
    if pode_pular and camadas_estado.inalterada(db, assin):
        ex.etapa, ex.processadas_etapa, ex.total_etapa, ex.atualizado_em = "concluida", 0, 0, datetime.now(UTC)
        db.add(Log(execucao_id=ex.id, nivel="INFO", mensagem=MSG_CAMADAS_MANTIDAS))
        resumo = MSG_CAMADAS_MANTIDAS
    else:
        total = int(db.scalar(select(func.count(func.distinct(func.concat(
            RegistroBronze.sistema_origem, "|", RegistroBronze.tabela, "|", RegistroBronze.id_origem))))
            .where(RegistroBronze.quarentena.is_(None))) or 0)
        t0 = _inicio_etapa(db, ex, "prata", total)  # faz commit: a trava de transação das camadas vem depois
        from app.services import trava as tv
        tv.aguarda_camadas(db, ex.id)  # prata/ouro são globais: espera outra reconstrução (amostra de outro conector)
        # CC8.5: prata e ouro numa única transação; se cair no meio, as duas voltam ao estado anterior (bronze intacta).
        # Etapa, contador e logs de início/fim vão por conexão separada (visíveis durante a transação).
        from app.services import subetapa as sub
        try:
            with sub.Pulso(ex.id):  # CT16/CT17: sinal a cada 30 s mesmo dentro de uma consulta longa
                med = sub.MedicaoComSinal(ex.id)
                sres = processamento.reconstruir(
                    db, progresso=lambda n, tot: (sinal_de_vida(ex.id, "prata", n, tot), med.subcontador(n, tot)),
                    medicao=med)
            confere_prata(db)  # CC11: antes do ouro; se falhar, a transação volta (prata/ouro anteriores ficam)
            _log_separado(ex.id, "prata", t0, sres)
            sinal_de_vida(ex.id, "ouro", 0, sres["vinculos"])
            _log_separado(ex.id, "ouro", None, None)
            t1 = time.monotonic()
            sub.marca(ex.id, "ouro", sub.TEXTO_OURO, 0, sres["vinculos"])
            with sub.Pulso(ex.id):
                gres = visao.reconstruir(db, progresso=lambda n, tot: (sinal_de_vida(ex.id, "ouro", n, tot),
                                                                      sub.sinal(ex.id, n, tot)))
        finally:
            sub.finaliza(ex.id)  # fecha a subetapa aberta mesmo se a prata/ouro falhar
        _log_separado(ex.id, "ouro", t1, gres)
        ex.etapa, ex.processadas_etapa, ex.atualizado_em = "concluida", sres["vinculos"], datetime.now(UTC)
        camadas_estado.registra(db, assin, ex.id)  # mesma transação da prata/ouro (commit no _finaliza)
        resumo = f"silver={sres} gold={gres}"
    lido = f"lidos={ex.lidos} novos={ex.novos} atualizados={ex.atualizados} ignorados={ex.ignorados}"
    if parcial_ate is not None:  # PP2/PP3: sem reconciliação (a leitura não terminou); checkpoint intacto
        return _finaliza(db, ex, STATUS_PARCIAL, f"Camadas sobre leitura parcial (até {parcial_ate}) de "
                                                 f"{NOMES.get(conector, conector)}: {resumo}. Não é carga completa: o checkpoint "
                                                 "continua aberto e a próxima carga segue de onde parou.",
                         {"camadas_parcial": True, "ate": parcial_ate})
    if ex.modo == "historica":
        # A fatia que fecha o buraco é o único momento em que a histórica reconstrói prata/ouro (~3 h).
        # Não há reconciliação com COUNT(*) da origem: a conta corrente não é contada.
        return _finaliza(db, ex, "sucesso",
                         f"Carga histórica de {NOMES[conector]} concluída (conta corrente na janela da incremental): "
                         f"{lido} {resumo}")
    if ex.modo == "incremental":  # a reconciliação compara com o COUNT(*) da última completa: não vale aqui
        return _finaliza(db, ex, "sucesso", f"Carga incremental de {NOMES.get(conector, conector)} concluída: {lido} {resumo}")
    rec = reconciliacao(db, sistema)
    ok = all(r["ok"] for r in rec.values())
    db.add(Log(execucao_id=ex.id, nivel="INFO" if ok else "WARN",
               mensagem="Reconciliação bronze x origem: " + "; ".join(
                   f"{t} origem={r['origem']} bronze={r['bronze']} quarentena={r['quarentena']}" for t, r in rec.items())))
    quar_total = sum(r["quarentena"] for r in rec.values())
    pulos = int(db.scalar(select(func.count()).select_from(RegistroBronze).where(  # Info TL 30/10: separa os motivos
        RegistroBronze.sistema_origem == sistema, RegistroBronze.quarentena == "sil_resposta_inesperada")) or 0)
    quar = max(quar_total - pulos, 0)  # chave nula e demais motivos (texto de sempre)
    res_rec = ("ok com pendências" if quar_total else "ok") if ok else "divergente"
    aviso = tabelas_vazias.alerta(ex)
    _finaliza(db, ex, "sucesso", f"Carga completa de {NOMES.get(conector, conector)} concluída: {lido} {resumo} "
                                 f"reconciliacao={res_rec}"
                                 + (f"; {quar} linha(s) em quarentena (chave nula)" if quar else "")
                                 + (f"; {pulos} Sequencia(s) pulada(s) em quarentena (resposta inesperada da API SIL)"
                                    if pulos else "")
                                 + (f". {aviso['texto']}" if aviso else ""),
              {"alerta": aviso["codigo"], "tabelas_vazias": aviso["tabelas"]} if aviso else None)


def _valores_chave(r, ord_: tuple[str, ...], cols: tuple[str, ...]) -> tuple:
    if isinstance(r, dict):
        return tuple(r.get(c) for c in ord_)
    return tuple(r[cols.index(c)] for c in ord_)


def _msg_lista_antiga(tabela: str, spec: dict, bruto: list) -> str:
    legada = tuple(spec.get("ordem_legada") or ())
    if legada and len(bruto) == len(legada):
        return (f"Checkpoint de {tabela} está na ordem antiga ({', '.join(legada)}), sem versão, "
                f"com {len(bruto)} valores. Essa tupla não traz todas as colunas da PK "
                f"({', '.join(spec['ordem'])}) e não foi migrada nem reinterpretada. "
                "Zere ultima_chave desta tabela para recomeçar do início da PK. "
                "Tentar de novo sem zerar repete esta recusa. A identidade na bronze não muda; reler não troca o id.")
    return (f"Checkpoint de {tabela} é uma lista sem versão ({len(bruto)} valores) e não é a PK versionada "
            f"({', '.join(spec['ordem'])}). Não foi reinterpretado. "
            "Zere ultima_chave desta tabela para recomeçar do início da PK. "
            "Tentar de novo sem zerar repete esta recusa.")


def fecha_cursor(sistema: str, tabela: str, valores: tuple):
    """JSON do checkpoint. Tabela com keyset versionado grava o envelope; as demais, a lista de sempre."""
    spec = keyset_de(sistema, tabela)
    cod = codifica_chave(valores)
    if not spec:
        return cod
    return {"v": int(spec["versao"]), "ordem": list(spec["ordem"]), "valores": cod}


def abre_cursor(sistema: str, tabela: str, bruto):
    """Tupla do keyset, ou None no início. Ordem/versão diferente levanta CheckpointIncompativel sem reler o valor."""
    spec = keyset_de(sistema, tabela)
    if not spec:
        return decodifica_chave(bruto)
    if bruto is None:
        return None
    if isinstance(bruto, list):
        raise CheckpointIncompativel(_msg_lista_antiga(tabela, spec, bruto))
    if not isinstance(bruto, dict) or set(bruto) != {"v", "ordem", "valores"}:
        raise CheckpointIncompativel(
            f"Checkpoint de {tabela} não está no envelope versionado (v, ordem, valores). "
            "Não foi reinterpretado. Zere ultima_chave desta tabela para recomeçar do início da PK. "
            "Tentar de novo sem zerar repete esta recusa. A identidade na bronze não muda.")
    if bruto.get("v") != spec["versao"] or list(bruto.get("ordem") or []) != list(spec["ordem"]):
        raise CheckpointIncompativel(
            f"Checkpoint de {tabela} está na versão {bruto.get('v')!r}, diferente da versão {spec['versao']} "
            f"({', '.join(spec['ordem'])}). Não foi reinterpretado. "
            "Zere ultima_chave desta tabela para recomeçar do início da PK. "
            "Tentar de novo sem zerar repete esta recusa. A identidade na bronze não muda.")
    vals = bruto["valores"]
    if not isinstance(vals, list) or len(vals) != len(spec["ordem"]):
        raise CheckpointIncompativel(
            f"Checkpoint de {tabela} versão {spec['versao']} não tem {len(spec['ordem'])} valores. "
            "Não foi reinterpretado. Zere ultima_chave desta tabela.")
    cursor = decodifica_chave(vals)
    if any(v is None for v in cursor):
        raise CheckpointIncompativel(
            f"Checkpoint de {tabela} contém NULL na PK. Não há seek seguro e o valor não foi reinterpretado. "
            "Zere ultima_chave desta tabela.")
    return cursor


def _cursor_recusado(sistema: str, tabela: str, bruto) -> bool:
    try:
        abre_cursor(sistema, tabela, bruto)
    except CheckpointIncompativel:
        return True
    return False


def mensagem_cursor_bloqueado(db: Session, sistema: str) -> str | None:
    """Texto da recusa quando um checkpoint parcial usaria a ordem antiga. Ciclo todo concluído recomeça e não bloqueia."""
    tabelas = cc.tabelas_do_conector(sistema)
    cps = list(db.scalars(select(CheckpointCarga).where(CheckpointCarga.sistema == sistema, _do_ambiente(sistema))))
    por = {c.tabela: c for c in cps}
    if tabelas and all(por.get(t) is not None and por[t].concluida for t in tabelas):
        return None
    for t in tabelas:
        c = por.get(t)
        if c is None or c.ultima_chave is None:
            continue
        try:
            abre_cursor(sistema, t, c.ultima_chave)
        except CheckpointIncompativel as exc:
            return str(exc)
    return None


def le_proxima_pagina(leitor, conn, sistema: str, tabela: str, pol, cursor: tuple | None, limite: int,
                      desde: tuple | None = None, ate: tuple | None = None):
    """Lê uma página. Devolve (linhas, próximo cursor em memória, JSON para o checkpoint ou None)."""
    spec = keyset_de(sistema, tabela)
    kw = {}
    if desde is not None:
        kw["desde"] = desde
    if ate is not None:
        kw["ate"] = ate
    if spec:
        kw["alinhada"] = True
    brutas = leitor.ler_pagina(conn, tabela, pol, ordem(sistema, tabela), cursor, limite, **kw)
    if not brutas:
        return brutas, cursor, None
    cols = pol.colunas_select(tabela)
    valores = _valores_chave(brutas[-1], ordem(sistema, tabela), cols)
    return brutas, valores, fecha_cursor(sistema, tabela, valores)


def codifica_chave(valores: tuple) -> list:
    """Valor da chave -> JSON com o tipo preservado (datetime/date/Decimal/bytes) para reenviar como parâmetro."""
    out = []
    for v in valores:
        if isinstance(v, datetime):
            out.append({"dt": v.isoformat()})
        elif isinstance(v, date):
            out.append({"d": v.isoformat()})
        elif isinstance(v, Decimal):
            out.append({"dec": str(v)})
        elif isinstance(v, (bytes, bytearray)):
            out.append({"hex": bytes(v).hex()})
        else:
            out.append(v)
    return out


def decodifica_chave(j: list | None) -> tuple | None:
    if j is None:
        return None
    out = []
    for v in j:
        if isinstance(v, dict) and len(v) == 1:
            (k, x), = v.items()
            v = {"dt": datetime.fromisoformat, "d": date.fromisoformat, "dec": Decimal, "hex": bytes.fromhex}[k](x)
        out.append(v)
    return tuple(out)


def reconciliacao(db: Session, sistema: str) -> dict[str, dict]:
    """Bronze (chaves distintas por tabela) x COUNT(*) da origem lido no início da carga: ok só se forem iguais
    (bronze acima = registro que saiu da origem ou chave antiga; bronze abaixo = faltou linha).
    `ocultas` (#35): quantas das linhas em quarentena são SEI reclassificado para restrito (só a contagem, sem id
    nem valor); o total bruto continua igual para bater com a origem."""
    from app.explorador.servico import QUAR_OCULTA
    out = {}
    for cp in db.scalars(select(CheckpointCarga).where(CheckpointCarga.sistema == sistema, _do_ambiente(sistema)).order_by(CheckpointCarga.id)):
        def conta(quar: bool) -> int:
            return int(db.scalar(select(func.count(func.distinct(RegistroBronze.id_origem))).where(
                RegistroBronze.sistema_origem == sistema, RegistroBronze.tabela == cp.tabela,
                RegistroBronze.quarentena.is_not(None) if quar else RegistroBronze.quarentena.is_(None))) or 0)
        b, q = conta(False), conta(True)
        oc = int(db.scalar(select(func.count(func.distinct(RegistroBronze.id_origem))).where(
            RegistroBronze.sistema_origem == sistema, RegistroBronze.tabela == cp.tabela,
            RegistroBronze.quarentena == QUAR_OCULTA)) or 0)
        if cp.total_origem is None:  # origem sem contagem (API SIL ou PK só no catálogo): não há com o que comparar
            item = {"origem": None, "bronze": b, "quarentena": q, "ocultas": oc, "ok": True, "status": "sem_contagem"}
            if (keyset_de(sistema, cp.tabela) or {}).get("prova") == "catalogo_pk":
                item["prova"] = "catalogo_pk"
            out[cp.tabela] = item
            continue
        ok = b + q == cp.total_origem  # CC9: bronze + quarentena == origem, exato
        out[cp.tabela] = {"origem": cp.total_origem, "bronze": b, "quarentena": q, "ocultas": oc, "ok": ok,
                          "status": ("ok_com_pendencias" if q else "ok") if ok else "divergente"}
    return out


MOTIVOS_QUARENTENA = {MOTIVO_CHAVE_NULA: "Chave nula na origem",
                      "sil_resposta_inesperada": "Sequencia pulada: resposta inesperada da API SIL"}


def quarentena(db: Session, conector: str) -> list[dict]:
    """CC9.2: detalhe só para admin, sem valores da linha (nem CPF): tabela, motivo, campos nulos, id (hash), data."""
    sistema = _sistema(conector)
    q = select(RegistroBronze.id, RegistroBronze.tabela, RegistroBronze.quarentena, RegistroBronze.quarentena_campos,
               RegistroBronze.id_origem, RegistroBronze.extraido_em).where(
        RegistroBronze.sistema_origem == sistema, RegistroBronze.quarentena.is_not(None)).order_by(RegistroBronze.id)
    return [{"id": r.id, "tabela": r.tabela, "motivo": MOTIVOS_QUARENTENA.get(r.quarentena, r.quarentena), "campos_nulos": r.quarentena_campos or [], "referencia": r.id_origem,
             "extraido_em": r.extraido_em} for r in db.execute(q.limit(1000))]


def situacao(db: Session, conector: str) -> dict:
    """Estado para a UI: liberação, última carga completa (progresso ou card final) e contagens das camadas."""
    sistema = _sistema(conector)
    ex = db.scalar(select(Execucao).where(Execucao.tipo == TIPO, Execucao.sistema == sistema)
                   .order_by(Execucao.id.desc()).limit(1))
    cps = list(db.scalars(select(CheckpointCarga).where(CheckpointCarga.sistema == sistema, _do_ambiente(sistema))))
    motivo = motivo_bloqueio(db, conector) if conector in cc.CONECTORES else None
    if motivo is None and (ex is None or ex.status != "em_andamento"):
        motivo = motivo_pausada_agenda(db, conector)  # CT26: card mostra o motivo e desabilita o botão
    if motivo is None and (ex is None or ex.status != "em_andamento"):
        motivo = recursos.motivo_disco_cheio(exige_leitura=True)
    execucao, sem_progresso = None, False
    if ex is not None and ex.status == "em_andamento":
        visto = ex.atualizado_em or ex.iniciado_em
        if visto is not None and visto.tzinfo is None:
            visto = visto.replace(tzinfo=UTC)
        sem_progresso = visto is not None and (datetime.now(UTC) - visto).total_seconds() > 60 * get_settings().carga_alerta_min
        if sem_progresso and _trava_livre(db, sistema):  # nenhum processo segura a trava: a thread morreu
            _interrompe_orfa(db, ex, "sistema", "thread da carga parou")
            db.commit()
            sem_progresso = False
    if ex is not None:
        execucao = {
            "id": ex.id, "status": ex.status, "usuario": ex.usuario, "iniciado_em": ex.iniciado_em,
            "finalizado_em": ex.finalizado_em, "lidos": ex.lidos, "novos": ex.novos, "atualizados": ex.atualizados,
            "ignorados": ex.ignorados, "lotes": ex.lotes, "gravados": ex.novos + ex.atualizados,
            "total_origem": ex.total_origem, "processados": sum(c.posicao for c in cps),
            # CC12 (Designer): "X de N tabelas já lidas" no card da carga pausada
            "tabelas_lidas": sum(1 for c in cps if c.concluida), "tabelas_total": len(cc.tabelas_do_conector(sistema)), "tabela_atual": ex.tabela_atual,
            "pausa_motivo": ex.pausa_motivo, "cancelamento_pedido": bool(ex.cancelar), "mensagem": ex.mensagem,
            "erro": ex.erro_publico(), "alerta": ex.alerta_publico(), "status_texto": STATUS_TEXTO.get(ex.status, ex.status),
            "etapa": ex.etapa, "etapa_nome": NOME_ETAPA.get(ex.etapa or ""), "processadas_etapa": ex.processadas_etapa,
            "total_etapa": ex.total_etapa, "atualizado_em": ex.atualizado_em, "sem_progresso": sem_progresso,
            "alerta_min": get_settings().carga_alerta_min, "pode_retomar_camadas": pode_retomar_camadas(db, sistema),
            "pode_camadas_parcial": ex.status != "em_andamento" and pode_camadas_parcial(db, sistema)}
    from app.services import contagens_cache
    camadas, atualizando = contagens_cache.obter(db, f"completa:{sistema}", lambda s: contagens_card(s, sistema))
    sem_retrato = camadas is None
    # cache frio: null (a tela mostra "—"), nunca 0 — zero parece perda de dados (TL #56)
    camadas = camadas or {"camadas": {"bronze": None, "prata": None, "pendencias": None, "gerados_prata": None},
                          "quarentena": None}
    return {
        "conector": conector, "liberada": motivo is None, "motivo": motivo, "execucao": execucao,
        "camadas": camadas["camadas"], "contagens_atualizando": atualizando or sem_retrato,
        "reconciliacao": reconciliacao(db, sistema) if ex is not None and ex.status == "sucesso" else None,
        "quarentena": camadas["quarentena"],
    }


def contagens_card(db: Session, sistema: str) -> dict:
    """Contagens pesadas do card (só SELECT no Postgres), lidas pelo contagens_cache."""
    return {
        "camadas": {
            "bronze": bronze_do_sistema(db, sistema),
            "prata": int(db.scalar(select(func.count()).select_from(Vinculo).where(Vinculo.sistema == sistema)) or 0),
            "pendencias": int(db.scalar(select(func.count()).select_from(CorrelacaoPendente).where(
                CorrelacaoPendente.sistema == sistema, CorrelacaoPendente.status == "pendente")) or 0),
            # CC11: "Registros gerados na prata" (vínculos + pendências), linha separada do contador da etapa
            "gerados_prata": int(db.scalar(select(func.count()).select_from(Vinculo).where(Vinculo.sistema == sistema))
                                 or 0) + int(db.scalar(select(func.count()).select_from(CorrelacaoPendente).where(
                                     CorrelacaoPendente.sistema == sistema)) or 0)},
        "quarentena": int(db.scalar(select(func.count()).select_from(RegistroBronze).where(
            RegistroBronze.sistema_origem == sistema, RegistroBronze.quarentena.is_not(None))) or 0),
    }


def _rotulo(ex: Execucao) -> str:
    return "incremental" if ex.modo == "incremental" else "completa"


def marca_dagua(db: Session, sistema: str, tabela: str):
    """IN2: maior data de alteração já gravada na bronze para a tabela, menos a margem (CARGA_INCREMENTAL_MARGEM_H).
    Devolve datetime ingênuo (como a origem guarda) ou None (sem histórico: a tabela é lida por inteiro)."""
    from datetime import timedelta
    maior = db.scalar(select(func.max(RegistroBronze.atualizado_origem_em)).where(
        RegistroBronze.sistema_origem == sistema, RegistroBronze.tabela == tabela, RegistroBronze.quarentena.is_(None)))
    if maior is None:
        return None
    return maior.replace(tzinfo=None) - timedelta(hours=get_settings().carga_incremental_margem_h)


def _executa_incremental(db: Session, ex: Execucao, conector: str, sistema: str, leitor) -> None:
    """IN2: lê só as linhas com campo incremental >= marca d'água. A conta corrente grava o keyset v2 a cada lote:
    a agenda da dívida é incremental, e sem esse checkpoint uma queda (20047) não deixava de onde retomar.
    As demais tabelas seguem com o keyset em memória. Exclusões na origem ficam para a completa periódica."""
    s = get_settings()
    pol = politica(sistema)
    tabelas = cc.tabelas_do_conector(sistema)
    cc._garante_catalogo(db, sistema, tabelas)
    _registra_origem(ex.id, conector, db, sistema, tabelas, "incremental")
    ex.etapa, ex.processadas_etapa, ex.total_etapa, ex.total_origem = "leitura", 0, None, None
    ex.atualizado_em = datetime.now(UTC)
    db.commit()
    t_leitura = time.monotonic()
    conn = leitor.abrir()
    pulso = _pulso_leitura(ex.id)  # D1: sinal a cada 30 s mesmo com a origem lenta
    puladas: list[tuple[str, str]] = []
    try:
        from app.services import carga_divida_cc as dcc
        for t in tabelas:
            motivo = cc.recurso_ignorado(leitor, t)
            if motivo:
                puladas.append((t, motivo))
                log.warning("%s", motivo)
                db.add(Log(execucao_id=ex.id, nivel="WARN", mensagem=motivo))
                db.commit()
                continue
            m = MAPEAMENTOS[(sistema, t)]
            cols = pol.colunas_select(t)
            campo = m.get("campo_incremental")
            especial = dcc.desde_conta_corrente(db, ex.id, sistema, t, campo, cols)
            if especial is not None:
                desde, aviso = especial
                if aviso:
                    db.add(Log(execucao_id=ex.id, nivel="WARN", mensagem=aviso))
                db.add(Log(execucao_id=ex.id, nivel="INFO", mensagem=(
                    f"{sistema}.{t}: incremental na janela de {dcc.janela_dias()} dias "
                    f"desde {desde[1]:%Y-%m-%d} ({desde[0]})")))
            else:
                marca = marca_dagua(db, sistema, t) if campo and campo in cols else None
                desde = (campo, marca) if marca is not None else None
                db.add(Log(execucao_id=ex.id, nivel="INFO", mensagem=(
                    f"{sistema}.{t}: incremental desde {marca:%Y-%m-%d %H:%M} ({campo})" if desde
                    else f"{sistema}.{t}: sem campo incremental ou sem histórico na bronze, leitura completa da tabela")))
            ex.tabela_atual = t
            db.commit()
            cp_cc = None
            if dcc.protegida(sistema, t):
                cp_cc = dcc._cp(db, criar=True)
                if cp_cc.concluida:
                    cp_cc.concluida = False
                    cp_cc.ultima_chave = None
                    cp_cc.posicao = 0
                    db.commit()
                    ultima = None
                else:
                    ultima = abre_cursor(sistema, t, cp_cc.ultima_chave)
            else:
                ultima = None
            while True:
                db.refresh(ex)
                if ex.cancelar:
                    ex.tabela_atual = None
                    return _finaliza(db, ex, "cancelada", f"Carga incremental de {NOMES.get(conector, conector)} cancelada. "
                                                          "O que já entrou foi mantido.")
                disco = recursos.motivo_disco_cheio(recursos.limite_pausa(), exige_leitura=True)
                if disco:
                    ex.pausa_motivo, ex.tabela_atual = disco, None
                    return _finaliza(db, ex, "pausada", f"Carga incremental pausada: {disco}")
                sinal_de_vida(ex.id, "leitura", ex.processadas_etapa, None)
                _subetapa_leitura(ex.id, t, ex.processadas_etapa, None)
                try:
                    if dcc.protegida(sistema, t):
                        conn, (brutas, ultima, persistido) = dcc.ler_com_retry(
                            leitor, conn, sistema, t, pol, ultima, s.carga_lote, desde=desde, ex_id=ex.id)
                    else:
                        brutas, ultima, persistido = le_proxima_pagina(
                            leitor, conn, sistema, t, pol, ultima, s.carga_lote, desde=desde)
                except dcc.QuedaConexao:
                    ex.pausa_motivo, ex.tabela_atual = "queda_origem_20047", None
                    return _finaliza(db, ex, "pausada", dcc.MSG_PAUSA)
                boas, pulos = separa_pulos_sil(brutas)
                linhas = [linha_json(r, cols) for r in boas]
                if brutas:
                    quarentena_pulos_sil(db, ex, sistema, t, pulos)
                if linhas:
                    c = ingere(db, sistema, t, m["chave"], campo, linhas, ex.id, s.carga_lote,
                               rowversion=m.get("rowversion"), confirmar=False)
                    for k in ("lidos", "novos", "atualizados", "ignorados", "lotes"):
                        setattr(ex, k, (getattr(ex, k) or 0) + c[k])
                ex.processadas_etapa = (ex.processadas_etapa or 0) + len(linhas)
                ex.atualizado_em = datetime.now(UTC)
                if cp_cc is not None and persistido is not None:
                    cp_cc.ultima_chave = persistido
                    cp_cc.posicao = (cp_cc.posicao or 0) + len(linhas)
                    cp_cc.execucao_id = ex.id
                    cp_cc.concluida = False
                    cp_cc.atualizado_em = datetime.now(UTC)
                if cp_cc is not None and len(brutas) < s.carga_lote:
                    cp_cc.concluida = True
                    cp_cc.atualizado_em = datetime.now(UTC)
                db.commit()
                parcial = _parcial(conn)
                if parcial is not None:
                    ex.tabela_atual = None
                    return _finaliza_parcial(db, ex, conector, parcial, t_leitura)
                if len(brutas) < s.carga_lote:
                    break
                if s.carga_pausa_ms:
                    time.sleep(s.carga_pausa_ms / 1000)
        ex.tabela_atual = None
        _fim_etapa(db, ex, "leitura", t_leitura, {"lidos": ex.lidos, "novos": ex.novos, "modo": "incremental"})
    finally:
        pulso.__exit__(None, None, None)
        try:
            conn.close()
        except Exception:  # noqa: BLE001 - a conexão já pode ter caído no 20047
            pass
    _camadas(db, ex, conector, sistema)
    _anexa_puladas(db, ex, puladas)

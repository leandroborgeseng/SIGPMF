"""U-VIS: visualização do portal pelo servidor, sem sessão do cidadão. Dados ZZTESTE."""
import os
import unittest
from datetime import UTC, date, datetime, timedelta

import jwt

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite://")
os.environ.setdefault("JWT_SECRET", "somente-teste-plano-governo-2026")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.db import get_db  # noqa: E402
from app.core.permissoes import PERMISSAO_VISUALIZAR_COMO, permissoes_de, tem_permissao  # noqa: E402
from app.core.security import cria_token  # noqa: E402
from app.models.base import Base  # noqa: E402
from app.models.camadas import Cidadao, DadoGold, Endereco, Identificador, Imovel, ImovelPossuidor, Lancamento  # noqa: E402
from app.models.controle import Auditoria, Usuario  # noqa: E402
from app.portal_cidadao.modelos import AcessoCidadao  # noqa: E402
from app.portal_cidadao.rotas import portal  # noqa: E402
from app.portal_cidadao.servico import COOKIE  # noqa: E402
from app.portal_cidadao.visualizar import (  # noqa: E402
    HEADER_MOTIVO,
    HEADER_VIS,
    resposta_se_escrita_bloqueada,
    visualizar,
)

CID = "zz-cid-vis"
CPF = "52998224725"
MOTIVO = "ZZTESTE atendimento no balcao"
NOME = "ZZTESTE MARIA"


class TestVisualizarComo(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
            execution_options={"schema_translate_map": {"controle": None, "silver": None, "gold": None}})
        Base.metadata.create_all(self.engine, tables=[t.__table__ for t in (
            AcessoCidadao, Auditoria, Usuario, Cidadao, Identificador, DadoGold, Imovel, ImovelPossuidor, Lancamento, Endereco)])
        with Session(self.engine) as db:
            db.add(Usuario(email="admin.zzteste@example.invalid", nome="Servidor ZZTESTE", perfil="admin", senha_hash="x"))
            db.add(Usuario(email="leitura.zzteste@example.invalid", nome="Leitura ZZTESTE", perfil="leitura", senha_hash="x"))
            db.add(Usuario(email="lgpd.zzteste@example.invalid", nome="LGPD ZZTESTE", perfil="admin_lgpd", senha_hash="x"))
            db.add(Cidadao(cidadao_id=CID, nome=NOME, data_nascimento=date(1985, 5, 12), falecido=False))
            db.add(Identificador(cidadao_id=CID, tipo="cpf", valor=CPF))
            db.add(DadoGold(cidadao_id=CID, dominio="identificacao", campo="endereco", valor="Rua ZZTESTE, 100",
                            sistema="ZZTESTE", mais_recente=True))
            db.add(DadoGold(cidadao_id=CID, dominio="identificacao", campo="sexo", valor="2",
                            sistema="ZZTESTE", mais_recente=True))
            db.add(Lancamento(id=1, chave_origem="zzteste-1", exercicio=2026, tributo="IPTU", parcela=1,
                              cidadao_id=CID, valor=10, pago=False))
            db.commit()
            self.admin = self._usuario(db, "admin.zzteste@example.invalid")
            self.leitura = self._usuario(db, "leitura.zzteste@example.invalid")
            self.lgpd = self._usuario(db, "lgpd.zzteste@example.invalid")
        app = FastAPI()
        app.include_router(portal, prefix="/api")
        app.include_router(visualizar, prefix="/api")

        @app.middleware("http")
        async def bloqueio(req, call_next):
            resp = resposta_se_escrita_bloqueada(req)
            if resp is not None:
                return resp
            return await call_next(req)

        def banco():
            with Session(self.engine) as db:
                yield db

        app.dependency_overrides[get_db] = banco
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        self.engine.dispose()

    @staticmethod
    def _usuario(db, email):
        row = db.scalar(select(Usuario).where(Usuario.email == email))
        return type("U", (), {"id": row.id, "email": row.email, "perfil": row.perfil, "nome": row.nome})()

    def token(self, usuario):
        return {"Authorization": f"Bearer {cria_token(usuario)}"}

    def vis(self, usuario, motivo=MOTIVO):
        return {**self.token(usuario), HEADER_VIS: CID, HEADER_MOTIVO: motivo}

    def sessoes_cidadao(self):
        with Session(self.engine) as db:
            return db.scalar(select(func.count()).select_from(AcessoCidadao).where(
                AcessoCidadao.tipo.in_(("sessao", "sessao_teste"))))

    def auditoria(self, acao):
        with Session(self.engine) as db:
            return list(db.scalars(select(Auditoria).where(Auditoria.acao == acao)))

    def test_permissao_so_admin(self):
        self.assertTrue(tem_permissao("admin", PERMISSAO_VISUALIZAR_COMO))
        self.assertEqual(permissoes_de("admin"), [PERMISSAO_VISUALIZAR_COMO])
        for perfil in ("admin_lgpd", "operador", "leitura"):
            self.assertFalse(tem_permissao(perfil, PERMISSAO_VISUALIZAR_COMO))
            self.assertEqual(permissoes_de(perfil), [])

    def test_sem_permissao_403(self):
        for usuario in (self.leitura, self.lgpd):
            r = self.client.post(f"/api/portal/visualizar/{CID}", headers=self.token(usuario), json={"motivo": MOTIVO})
            self.assertEqual(r.status_code, 403, usuario.perfil)
            self.assertNotIn("set-cookie", {k.lower() for k in r.headers})
        negados = self.auditoria("portal_visualizar_negado")
        self.assertEqual(len(negados), 2)
        self.assertEqual({a.detalhe["servidor_id"] for a in negados}, {self.leitura.id, self.lgpd.id})
        self.assertEqual(self.sessoes_cidadao(), 0)

    def test_abertura_audita_sem_cookie_e_cpf_mascarado(self):
        r = self.client.post(f"/api/portal/visualizar/{CID}", headers=self.token(self.admin), json={"motivo": MOTIVO})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("set-cookie", {k.lower() for k in r.headers})
        self.assertIsNone(self.client.cookies.get(COOKIE))
        self.assertNotIn(CPF, r.text)
        corpo = r.json()
        self.assertEqual(corpo["nome"], NOME)
        self.assertIn("*", corpo["cpf"])
        self.assertTrue(corpo["modo_visualizacao"])
        self.assertEqual(corpo["csrf"], "")
        self.assertEqual(self.sessoes_cidadao(), 0)
        a = self.auditoria("portal_visualizar_abertura")
        self.assertEqual(len(a), 1)
        d = a[0].detalhe
        self.assertEqual(a[0].usuario, "admin.zzteste@example.invalid")
        self.assertEqual(a[0].ip, "testclient")
        self.assertEqual(d["servidor_id"], self.admin.id)
        self.assertEqual(d["servidor_nome"], "Servidor ZZTESTE")
        self.assertEqual(d["cidadao_id"], CID)
        self.assertEqual(d["motivo"], MOTIVO)
        self.assertTrue(d["em"].endswith("-03:00"), d["em"])
        self.assertNotIn("+00:00", d["em"])

    def test_cada_tela_e_auditada_e_cadastro_nao_revela_cpf(self):
        h = self.vis(self.admin)
        tela = self.client.post(f"/api/portal/visualizar/{CID}/telas", headers=h, json={"motivo": MOTIVO, "tela": "inicio"})
        self.assertEqual(tela.status_code, 200, tela.text)
        self.assertNotIn("set-cookie", {k.lower() for k in tela.headers})
        cad = self.client.get(f"/api/portal/visualizar/{CID}/cadastro", headers=h)
        self.assertEqual(cad.status_code, 200, cad.text)
        self.assertNotIn(CPF, cad.text)
        self.assertEqual(cad.json()["enderecos"][0]["valor"], "Rua ZZTESTE, 100")
        self.assertEqual(cad.json()["sexo"]["valor"], "2")
        self.assertEqual(cad.json()["sexo_rotulo"], "Feminino")
        vistas = self.auditoria("portal_visualizar_tela")
        self.assertEqual({v.detalhe["tela"] for v in vistas}, {"inicio", "cadastro"})
        for v in vistas:
            self.assertEqual(v.detalhe["servidor_id"], self.admin.id)
            self.assertEqual(v.detalhe["cidadao_id"], CID)
            self.assertEqual(v.detalhe["motivo"], MOTIVO)
            self.assertTrue(v.detalhe["em"].endswith("-03:00"))
            self.assertEqual(v.ip, "testclient")
        self.assertEqual(self.sessoes_cidadao(), 0)

    def test_escrita_do_portal_403_no_modo_visualizar(self):
        h = self.vis(self.admin)
        chamadas = [
            ("/api/portal/guias", {"tipo": "lancamento", "id": "1"}),
            ("/api/portal/identificar", {"cpf": CPF, "nascimento": "1985-05-12", "nome_mae": "Mae ZZTESTE"}),
            ("/api/portal/confirmar", {"desafio": "a" * 32, "codigo": "000000"}),
            ("/api/portal/sair", None),
            ("/api/portal/acesso-teste", {"cpf": CPF, "nascimento": "1985-05-12", "nome_mae": "Mae ZZTESTE"}),
        ]
        for path, corpo in chamadas:
            r = self.client.post(path, headers=h, json=corpo)
            self.assertEqual(r.status_code, 403, path)
            self.assertEqual(r.json()["detail"], "Nenhuma ação é possível na visualização do servidor.")
            self.assertNotIn("set-cookie", {k.lower() for k in r.headers})
            self.assertIsNone(r.cookies.get(COOKIE))
        self.assertEqual(self.sessoes_cidadao(), 0)
        self.assertIsNone(self.client.cookies.get(COOKIE))

    def test_sem_o_cabecalho_identificar_nao_e_bloqueado_como_visualizacao(self):
        r = self.client.post("/api/portal/identificar", json={"cpf": CPF, "nascimento": "1985-05-12", "nome_mae": "Mae ZZTESTE"})
        self.assertNotEqual(r.status_code, 403)
        self.assertIsNone(self.client.cookies.get(COOKIE))

    def test_sessao_do_servidor_expirada_nao_abre_e_nao_cria_cookie(self):
        expirado = jwt.encode(
            {"sub": self.admin.email, "perfil": "admin", "exp": datetime.now(UTC) - timedelta(minutes=5)},
            get_settings().jwt_secret, algorithm="HS256")
        r = self.client.post(f"/api/portal/visualizar/{CID}", headers={"Authorization": f"Bearer {expirado}"}, json={"motivo": MOTIVO})
        self.assertEqual(r.status_code, 401)
        self.assertNotIn("set-cookie", {k.lower() for k in r.headers})
        self.assertEqual(self.sessoes_cidadao(), 0)
        self.assertEqual(self.auditoria("portal_visualizar_abertura"), [])

    def test_motivo_curto_recusado(self):
        r = self.client.post(f"/api/portal/visualizar/{CID}", headers=self.token(self.admin), json={"motivo": "curto"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.auditoria("portal_visualizar_abertura"), [])
        self.assertEqual(self.sessoes_cidadao(), 0)

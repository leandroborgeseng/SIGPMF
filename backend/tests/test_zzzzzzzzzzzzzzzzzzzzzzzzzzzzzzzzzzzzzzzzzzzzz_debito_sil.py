"""PossuiDebito quase sempre verdadeiro: a tela mostra o aviso e a prata não muda."""
from sqlalchemy import delete, func, select

from app.models.camadas import EmpresaSil
from app.silver.faixa_lancamento import AVISO_DEBITO, aviso_debito_sil, mensagem_debito

PREFIXO = "ZZTESTE DEBITO"


def _limpa(db):
    db.execute(delete(EmpresaSil).where(EmpresaSil.nome.like(f"{PREFIXO}%")))
    db.commit()


def test_mil_com_s_avisa_e_sessenta_porcento_mostra_o_valor(db):
    assert mensagem_debito(1000, 1000) == AVISO_DEBITO
    assert mensagem_debito(1000, 600) is None
    assert mensagem_debito(999, 999) is None
    _limpa(db)
    db.add_all(EmpresaSil(ccm=8_100_000 + i, nome=f"{PREFIXO} {i}", possui_debito=True, documento=None)
               for i in range(1000))
    db.commit()
    try:
        total, com = db.execute(select(func.count(), func.count().filter(EmpresaSil.possui_debito.is_(True)))
                                .select_from(EmpresaSil)).one()
        assert aviso_debito_sil(db) == mensagem_debito(int(total), int(com))
        assert int(com) >= 1000 and aviso_debito_sil(db) == AVISO_DEBITO
        db.execute(delete(EmpresaSil).where(EmpresaSil.ccm.in_([8_100_000 + i for i in range(400)])))
        db.add_all(EmpresaSil(ccm=8_100_000 + i, nome=f"{PREFIXO} {i}", possui_debito=False, documento=None)
                   for i in range(400))
        db.commit()
        ainda = db.scalar(select(func.count()).select_from(EmpresaSil).where(
            EmpresaSil.nome.like(f"{PREFIXO}%"), EmpresaSil.possui_debito.is_(True)))
        assert ainda == 600
        total, com = db.execute(select(func.count(), func.count().filter(EmpresaSil.possui_debito.is_(True)))
                                .select_from(EmpresaSil)).one()
        assert aviso_debito_sil(db) == mensagem_debito(int(total), int(com))
        if int(total) == 1000:
            assert aviso_debito_sil(db) is None
    finally:
        _limpa(db)

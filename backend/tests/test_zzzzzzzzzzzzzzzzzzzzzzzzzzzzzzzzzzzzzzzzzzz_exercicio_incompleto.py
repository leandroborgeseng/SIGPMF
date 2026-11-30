"""Exercício corrente com menos de 20% das parcelas do anterior é fonte incompleta, não queda."""
from app.silver.faixa_lancamento import avisos_exercicio_incompleto


def test_iptu_2026_incompleto_e_iss_com_80_porcento_nao():
    contagens = {
        ("IPTU", 2025): 1000,
        ("IPTU", 2026): 2,
        ("ISS", 2025): 1000,
        ("ISS", 2026): 800,
    }
    assert avisos_exercicio_incompleto(contagens, 2026) == [
        "Exercício 2026 de IPTU incompleto na fonte (Financeiro)",
    ]


def test_vinte_porcento_nao_avisa_e_ano_anterior_vazio_tambem_nao():
    assert avisos_exercicio_incompleto({("IPTU", 2025): 1000, ("IPTU", 2026): 200}, 2026) == []
    assert avisos_exercicio_incompleto({("IPTU", 2025): 1000, ("IPTU", 2026): 199}, 2026) == [
        "Exercício 2026 de IPTU incompleto na fonte (Financeiro)",
    ]
    assert avisos_exercicio_incompleto({("IPTU", 2026): 2}, 2026) == []

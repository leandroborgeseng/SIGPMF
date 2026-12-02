"""Rótulo de sexo. Só códigos fictícios; nenhum cadastro real."""
import pytest

from app.identity.sexo import dado_com_rotulo, rotulo_sexo


@pytest.mark.parametrize("valor,esperado", [
    (1, "Masculino"),
    (2, "Feminino"),
    ("1", "Masculino"),
    ("2", "Feminino"),
    (" 2 ", "Feminino"),
    ("M", "Masculino"),
    ("m", "Masculino"),
    (" m ", "Masculino"),
    ("F", "Feminino"),
    ("f", "Feminino"),
    (" F ", "Feminino"),
    (0, "Não informado"),
    (3, "Não informado"),
    ("", "Não informado"),
    (None, "Não informado"),
    ("X", "Não informado"),
])
def test_rotulo_sexo(valor, esperado):
    assert rotulo_sexo(valor) == esperado


def test_dado_acrescenta_rotulo_sem_trocar_o_codigo():
    item = dado_com_rotulo({"campo": "sexo", "valor": " 2 "})
    assert item["valor"] == " 2 "
    assert item["rotulo"] == "Feminino"
    nome = dado_com_rotulo({"campo": "nome", "valor": "ZZTESTE"})
    assert "rotulo" not in nome

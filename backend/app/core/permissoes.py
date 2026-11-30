"""Permissões de produto por perfil. O admin recebe portal.visualizar_como."""

PERMISSAO_VISUALIZAR_COMO = "portal.visualizar_como"

_POR_PERFIL: dict[str, frozenset[str]] = {
    "admin": frozenset({PERMISSAO_VISUALIZAR_COMO}),
}


def permissoes_de(perfil: str) -> list[str]:
    return sorted(_POR_PERFIL.get(perfil, ()))


def tem_permissao(perfil: str, codigo: str) -> bool:
    return codigo in _POR_PERFIL.get(perfil, ())

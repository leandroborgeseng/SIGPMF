"""Erro explícito do backup e do restore. A mensagem não leva senha nem application key."""


class BackupErro(RuntimeError):
    """Falha de configuração, dump, envio ou restore. No boot, a migração não roda."""


class RecusaRestore(BackupErro):
    """Destino ou argumento recusado. O restore sai 2 e não chama pg_restore."""

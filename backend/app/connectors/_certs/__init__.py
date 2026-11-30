"""Intermediário público Certum DV TLS G2 R39, compartilhado pelos conectores HTTPS.

A cadeia de produção da Eddydata chega incompleta. O contexto abaixo soma esse
intermediário à confiança padrão. A verificação permanece ligada.
"""
import os
import ssl

PEM = os.path.join(os.path.dirname(__file__), "certum_dv_tls_g2_r39.pem")


def contexto_tls() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.load_verify_locations(PEM)
    return ctx

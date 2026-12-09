FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
# curl (healthcheck) e o cliente 16: pg_dump mais velho não lê o Postgres 16 do compose.
# A chave do apt.postgresql.org é a publicada pelo projeto; o pacote acompanha o codename da imagem.
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl ca-certificates \
 && install -d /usr/share/postgresql-common/pgdg \
 && curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
      https://www.postgresql.org/media/keys/ACCC4CF8.asc \
 && . /etc/os-release \
 && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" \
      > /etc/apt/sources.list.d/pgdg.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends postgresql-client-16 \
 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
# requirements.txt é o lock completo (gerado de requirements.in): --no-deps garante que nada fora dele seja resolvido na hora.
RUN pip install --no-cache-dir --no-deps -r requirements.txt && pip check
COPY . .
RUN useradd -r -u 10001 sigpmf && chown -R sigpmf /app
USER sigpmf
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --retries=6 CMD curl -fsS http://localhost:8000/health || exit 1
# Backup no-op se SIGPMF_BACKUP_B2 não for true. Saída diferente de 0 impede o alembic (não migra sem dump).
CMD ["sh", "-c", "python -m scripts.backup_antes_migracao && alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers"]

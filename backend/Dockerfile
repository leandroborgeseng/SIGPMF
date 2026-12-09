FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
# requirements.txt é o lock completo (gerado de requirements.in): --no-deps garante que nada fora dele seja resolvido na hora.
RUN pip install --no-cache-dir --no-deps -r requirements.txt && pip check
COPY . .
RUN useradd -r -u 10001 sigpmf && chown -R sigpmf /app
USER sigpmf
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --retries=6 CMD curl -fsS http://localhost:8000/health || exit 1
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers"]

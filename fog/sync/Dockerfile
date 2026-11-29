# imagen de fog-sync (cola offline y subida de lotes); multi arquitectura: amd64 y arm64
# el contexto de construccion es la carpeta fog/ (ver docker-compose.yml)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /srv

COPY sync/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# codigo compartido (esquema sqlite) y codigo del servicio
COPY comun ./comun
COPY sync/__init__.py ./sync/__init__.py
COPY sync/app ./sync/app

# usuario sin privilegios; el volumen fog-data se monta en /data con el mismo uid que fog-inferencia
RUN useradd --uid 10001 --no-create-home fog \
    && mkdir /data \
    && chown fog:fog /data
USER fog

CMD ["python", "-m", "sync.app.main"]

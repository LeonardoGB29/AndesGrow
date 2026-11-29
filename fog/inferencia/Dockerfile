# imagen de fog-inferencia (fastapi + random forest); multi arquitectura: amd64 y arm64
# el contexto de construccion es la carpeta fog/ (ver docker-compose.yml)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /srv

COPY inferencia/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# codigo compartido (esquema sqlite) y codigo del servicio
COPY comun ./comun
COPY inferencia/__init__.py ./inferencia/__init__.py
COPY inferencia/app ./inferencia/app
COPY inferencia/scripts ./inferencia/scripts
# cache de clima: permite entrenar el modelo en el primer arranque sin internet
COPY inferencia/data/clima_arequipa.json ./inferencia/data/clima_arequipa.json

# usuario sin privilegios; el volumen fog-data se monta en /data con el mismo uid que fog-sync
RUN useradd --uid 10001 --no-create-home fog \
    && mkdir /data \
    && chown fog:fog /data
USER fog

EXPOSE 8000

CMD ["uvicorn", "inferencia.app.main:app", "--host", "0.0.0.0", "--port", "8000"]

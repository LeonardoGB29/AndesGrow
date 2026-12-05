# imagen de fog-control (control plane: configuracion, comandos y modelo); multi arquitectura: amd64 y arm64
# el contexto de construccion es la carpeta fog/ (ver docker-compose.yml)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /srv

COPY control/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# codigo compartido (sqlite y configuracion remota) y codigo del servicio
COPY comun ./comun
COPY control/__init__.py ./control/__init__.py
COPY control/app ./control/app

# usuario sin privilegios; el volumen fog-data se monta en /data con el mismo uid que los otros servicios
RUN useradd --uid 10001 --no-create-home fog \
    && mkdir /data \
    && chown fog:fog /data
USER fog

CMD ["python", "-m", "control.app.main"]

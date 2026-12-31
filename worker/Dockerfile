FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PROMETHEUS_MULTIPROC_DIR=/tmp/edxso_prom_worker

WORKDIR /srv/app

RUN groupadd --gid 10001 appgroup && \
    useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin appuser && \
    mkdir -p /var/lib/edxso/results /tmp/edxso_prom_worker && \
    chown -R appuser:appgroup /var/lib/edxso /srv/app /tmp/edxso_prom_worker

COPY app/requirements.txt /srv/app/requirements.txt
RUN pip install --upgrade pip && pip install -r /srv/app/requirements.txt

COPY app /srv/app/app
COPY worker /srv/app/worker

USER 10001:10001

CMD ["python", "-m", "worker.worker"]

FROM mcr.microsoft.com/playwright/python:v1.51.0-noble

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /srv/probe
COPY synthetic/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY synthetic/probe.py ./

CMD ["python", "probe.py"]

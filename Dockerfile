FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 PIP_ROOT_USER_ACTION=ignore
WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY genealogy_agent genealogy_agent
COPY docker-entrypoint.sh /usr/local/bin/

ENV GENEALOGY_DATA=/data GENEALOGY_INBOX=/inbox GENEALOGY_KEY_FILE=/secrets/key GENEALOGY_BIND=0.0.0.0 \
    PYTHONPATH=/app HOME=/tmp
EXPOSE 8080
VOLUME ["/data", "/secrets"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4)"]
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["python", "-m", "genealogy_agent"]

# Kassensturz im Container: nur als Testversion mit Beispieldaten (Render, Docker auf deinem Rechner).
# Deine echten Konten gehören in das eingerichtete Kassensturz am Mac (install-mac.command), nie in einen
# Container: Die Testversion verweigert den Start, sobald die Datenbank echte Konten enthält
# (docs/security-model.md §3.20), und nur sie darf auf einer Netzwerk-Adresse lauschen.
FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY kassensturz ./kassensturz
RUN pip install --no-cache-dir .
COPY docker-entrypoint.py ./
ENV PYTHONUNBUFFERED=1 KASSENSTURZ_DATA=/data KASSENSTURZ_HOST=0.0.0.0 KASSENSTURZ_PORT=8484 TZ=Europe/Berlin \
    KASSENSTURZ_TEST_INSTANCE=1 KASSENSTURZ_DEMO=1
VOLUME /data
EXPOSE 8484
# A test copy loads the newest version from GitHub at every start unless KASSENSTURZ_AUTO_UPDATE=0
# (never on real data), see docker-entrypoint.py.
CMD ["python", "/app/docker-entrypoint.py"]

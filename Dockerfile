# Kassensturz im Container (z. B. auf einem NAS oder Raspberry Pi).
# Der DKB-Web-Login (Chrome) ist im Container nicht dabei; PSD2, FinTS, Trade Republic, E-Mail und CSV schon.
FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY kassensturz ./kassensturz
RUN pip install --no-cache-dir .
COPY docker-entrypoint.py ./
ENV PYTHONUNBUFFERED=1 KASSENSTURZ_DATA=/data KASSENSTURZ_HOST=0.0.0.0 KASSENSTURZ_PORT=8484 TZ=Europe/Berlin
VOLUME /data
EXPOSE 8484
# A test copy (KASSENSTURZ_TEST_INSTANCE=1) loads the newest version from GitHub at every start, see docker-entrypoint.py.
CMD ["python", "/app/docker-entrypoint.py"]

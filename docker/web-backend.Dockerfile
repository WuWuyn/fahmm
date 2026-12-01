FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp
WORKDIR /app
COPY pyproject.toml README.md requirements-web-preview.txt ./
COPY src ./src
COPY desktop/protocol ./desktop/protocol
RUN pip install --no-cache-dir . -r requirements-web-preview.txt waitress==3.0.2 \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin fahmm \
    && mkdir -p /var/lib/fahmm-stats && chown 10001:10001 /var/lib/fahmm-stats
USER 10001:10001
CMD ["python", "-m", "fahmm.web.container_server"]

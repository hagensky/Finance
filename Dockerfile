FROM python:3.13-slim

RUN pip install --no-cache-dir uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable \
    && useradd --uid 1000 --create-home finanzen \
    && install -d -o finanzen -m 700 /daten

USER finanzen
ENV PATH=/app/.venv/bin:$PATH FINANZEN_HOST=0.0.0.0 FINANZEN_DATA_DIR=/daten FINANZEN_BEHIND_PROXY=1
VOLUME /daten
EXPOSE 8765
HEALTHCHECK --interval=60s --timeout=5s --start-period=10s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/session', timeout=4)"]
CMD ["finanzen", "--kein-browser"]

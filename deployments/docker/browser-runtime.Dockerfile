FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 IPX_MOLI_BIN=/usr/local/bin/moli
ARG PIP_INDEX_URL=https://pypi.org/simple
ARG MOLI_INSTALLER_URL=https://github.com/lexmount/moli/releases/latest/download/moli-installer.sh
ENV PIP_INDEX_URL=${PIP_INDEX_URL}
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
RUN curl --proto '=https' --tlsv1.2 -fsSL "${MOLI_INSTALLER_URL}" | sh \
    && moli --version

COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.txt
COPY services ./services
COPY packages ./packages
COPY scripts ./scripts

RUN useradd --create-home --uid 10001 ipx \
    && mkdir -p /app/data /var/lib/ipx/browser-profiles \
    && chown -R ipx:ipx /app /var/lib/ipx
USER ipx
EXPOSE 8000 9222
CMD ["uvicorn", "services.browser_runtime.server:app", "--host", "0.0.0.0", "--port", "8000"]

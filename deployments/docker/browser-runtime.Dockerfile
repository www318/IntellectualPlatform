FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 IPX_MOLI_BIN=/usr/local/bin/moli
ARG PIP_INDEX_URL=https://pypi.org/simple
ARG MOLI_INSTALLER_URL=https://github.com/lexmount/moli/releases/latest/download/moli-installer.sh
ENV PIP_INDEX_URL=${PIP_INDEX_URL}
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl libfontconfig1 \
    && rm -rf /var/lib/apt/lists/*
RUN curl --proto '=https' --tlsv1.2 -fsSL "${MOLI_INSTALLER_URL}" | sh \
    && install -m 0755 /root/.local/bin/moli /usr/local/bin/moli \
    && moli --version

COPY requirements.txt pyproject.toml ./
RUN mkdir -p /tmp/ipx-wheelhouse \
    && pip download --no-cache-dir --retries 8 --timeout 120 --no-deps --only-binary=:all: \
       --dest /tmp/ipx-wheelhouse playwright==1.65.3 \
    && case "$(uname -m)" in \
         aarch64) wheel_hash=ab3661382c10e654ac9fb5623958d8d349d1971e078ee9ac58fe78f19395413f ;; \
         x86_64) wheel_hash=e1615b0858acfc20ca2b81bfdb74a0792a5e614889f296300d222446a55a77bf ;; \
         *) echo 'Unsupported Browser Runtime architecture' >&2; exit 1 ;; \
       esac \
    && echo "${wheel_hash}  $(find /tmp/ipx-wheelhouse -name 'playwright-1.65.3-*.whl' -print -quit)" | sha256sum -c - \
    && pip install --no-cache-dir --retries 8 --timeout 120 --find-links=/tmp/ipx-wheelhouse -r requirements.txt \
    && rm -rf /tmp/ipx-wheelhouse
COPY services ./services
COPY packages ./packages
COPY scripts ./scripts

RUN useradd --create-home --uid 10001 ipx \
    && mkdir -p /app/data /var/lib/ipx/browser-profiles \
    && chown -R ipx:ipx /app /var/lib/ipx
USER ipx
EXPOSE 8000 9222
CMD ["uvicorn", "services.browser_runtime.server:app", "--host", "0.0.0.0", "--port", "8000"]

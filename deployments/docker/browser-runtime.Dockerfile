FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 IPX_MOLI_BIN=/usr/local/bin/moli
ARG PIP_INDEX_URL=https://pypi.org/simple
ARG MOLI_VERSION=1.1.31
ENV PIP_INDEX_URL=${PIP_INDEX_URL}
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl libfontconfig1 \
    && rm -rf /var/lib/apt/lists/*
# 固定 release 版本并从官方 release 直接下载对应架构的二进制归档，先校验 SHA-256 再执行；
# 不执行远端安装脚本，也不跟随 GitHub 的滚动发布重定向。
RUN set -eux; \
    case "$(uname -m)" in \
      aarch64|arm64) moli_arch=aarch64-unknown-linux-gnu; \
                     moli_sha256=a836509e9428ea9d77bb3b384ccb28b507e9abdac70e29272432fe3f7b25315c ;; \
      x86_64|amd64)  moli_arch=x86_64-unknown-linux-gnu; \
                     moli_sha256=53fdb093864b67a645225cedf95f91ffd0243b000984ab80a48ddbdb43828f8b ;; \
      *) echo 'Unsupported Browser Runtime architecture' >&2; exit 1 ;; \
    esac; \
    curl --proto '=https' --tlsv1.2 -fsSL --retry 8 --retry-delay 2 \
      "https://github.com/lexmount/moli/releases/download/v${MOLI_VERSION}/moli-${moli_arch}.tar.gz" \
      -o /tmp/moli.tar.gz; \
    echo "${moli_sha256}  /tmp/moli.tar.gz" | sha256sum -c -; \
    mkdir -p /tmp/moli; \
    tar -xzf /tmp/moli.tar.gz -C /tmp/moli --strip-components=1; \
    test -f /tmp/moli/moli; \
    install -m 0755 /tmp/moli/moli /usr/local/bin/moli; \
    rm -rf /tmp/moli /tmp/moli.tar.gz; \
    moli --version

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

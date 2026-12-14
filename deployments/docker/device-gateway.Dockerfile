# 设备网关只需要 FastAPI + psycopg。复用 api.Dockerfile 会把 temporalio、boto3、
# qdrant-client、elasticsearch 等几十个与帧转发无关的包也装进来（镜像 ~1 GB，
# 构建要十几分钟）；这里只装真正 import 到的四个包。
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# 包索引可覆盖：默认官方 PyPI，受限网络下通过 build args 换成可达的镜像。
ARG PIP_INDEX_URL=https://pypi.org/simple
ENV PIP_INDEX_URL=${PIP_INDEX_URL}
WORKDIR /app

# httpx 只被 scripts/device_gateway_smoke.py 用来打内部接口；网关本体不依赖它，
# 但把冒烟脚本和网关放进同一个镜像，才能在容器网络内直接验证，不用额外开端口。
RUN pip install --no-cache-dir \
    "fastapi>=0.115,<1" \
    "uvicorn[standard]>=0.30,<1" \
    # pool：services/api/database.py 用 psycopg_pool 做连接池，缺了会在懒加载时报错。
    "psycopg[binary,pool]>=3.2,<4" \
    "httpx>=0.27,<1"

# 网关只用到 services/device_gateway、services/api 里的 database/secrets，
# 以及 services/agent_runtime/device_catalog（设备工具目录校验，纯标准库）。
COPY services/__init__.py ./services/__init__.py
COPY services/api/__init__.py ./services/api/__init__.py
COPY services/api/database.py ./services/api/database.py
COPY services/api/secrets.py ./services/api/secrets.py
COPY services/agent_runtime/__init__.py ./services/agent_runtime/__init__.py
COPY services/agent_runtime/device_catalog.py ./services/agent_runtime/device_catalog.py
COPY services/device_gateway ./services/device_gateway
COPY scripts/device_gateway_smoke.py ./scripts/device_gateway_smoke.py

RUN useradd --create-home --uid 10001 ipx && chown -R ipx:ipx /app
USER ipx
EXPOSE 8110
CMD ["python", "-m", "services.device_gateway.server"]

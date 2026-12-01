FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# 包索引可覆盖：默认官方 PyPI，受限网络下通过 build args 换成可达的镜像。
ARG PIP_INDEX_URL=https://pypi.org/simple
ENV PIP_INDEX_URL=${PIP_INDEX_URL}
WORKDIR /app
COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.txt
COPY services ./services
# Context ACL/抽取复用 packages（connector_hub、context_engine），镜像必须带上。
COPY packages ./packages
# 与 api 共用 workspace-data 卷，目录属主必须与运行时用户一致。
RUN useradd --create-home --uid 10001 mcp \
    && mkdir -p /var/lib/ipx/workspaces \
    && chown -R mcp:mcp /app /var/lib/ipx
USER mcp
EXPOSE 8104
CMD ["uvicorn", "services.mcp_server.main:app", "--host", "0.0.0.0", "--port", "8104"]

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.txt
COPY services ./services
# Context ACL/抽取复用 packages（connector_hub、context_engine），镜像必须带上。
COPY packages ./packages
RUN useradd --create-home --uid 10001 mcp && chown -R mcp:mcp /app
USER mcp
EXPOSE 8104
CMD ["uvicorn", "services.mcp_server.main:app", "--host", "0.0.0.0", "--port", "8104"]

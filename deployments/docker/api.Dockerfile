FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# 包索引可覆盖：默认官方 PyPI，受限网络下通过 build args 换成可达的镜像。
ARG PIP_INDEX_URL=https://pypi.org/simple
ENV PIP_INDEX_URL=${PIP_INDEX_URL}
WORKDIR /app
COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.txt
COPY services ./services
COPY packages ./packages
COPY scripts ./scripts
# 示例插件包：插件 E2E（scripts/e2e_plugin_flow.py）在容器内打包安装它。
COPY examples ./examples
# 仅作为 scripts/import_skills.py 的一次性导入源；运行时只读 skill_definitions。
COPY skills ./skills
# Agent 工作区目录必须存在且属于运行时用户：命名卷首次挂载时会继承镜像里
# 该路径的宿主机属主，否则非 root 进程无法在卷上建目录。
RUN useradd --create-home --uid 10001 ipx \
    && mkdir -p /app/data /var/lib/ipx/workspaces \
    && chown -R ipx:ipx /app /var/lib/ipx
USER ipx
EXPOSE 8000
CMD ["uvicorn", "services.api.main:app", "--host", "0.0.0.0", "--port", "8000"]

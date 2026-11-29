FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.txt
COPY services ./services
COPY packages ./packages
COPY scripts ./scripts
# 仅作为 scripts/import_skills.py 的一次性导入源；运行时只读 skill_definitions。
COPY skills ./skills
RUN useradd --create-home --uid 10001 ipx && mkdir -p /app/data && chown -R ipx:ipx /app
USER ipx
EXPOSE 8000
CMD ["uvicorn", "services.api.main:app", "--host", "0.0.0.0", "--port", "8000"]

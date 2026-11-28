# IPX MCP reference server — Python
FROM python:3.12-slim
WORKDIR /app
COPY server.py ./
ENV IPX_MCP_PORT=8201 IPX_MCP_AUTH_MODE=bearer PYTHONUNBUFFERED=1
EXPOSE 8201
# The bearer token is supplied at run time; it is never baked into the image.
CMD ["python", "server.py"]

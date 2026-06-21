FROM python:3.12-slim

WORKDIR /app
COPY server.py .

RUN pip install --no-cache-dir "mcp[cli]>=1.9" "httpx>=0.27"

ENV MCP_TRANSPORT=streamable-http
ENV MCP_PORT=8000

EXPOSE 8000
CMD ["python", "server.py"]

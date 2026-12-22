FROM python:3.12-slim
WORKDIR /app
ENV MEMORY_DB=/data/memory.db PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt ./
RUN pip install --no-cache-dir --require-hashes -r requirements.txt && mkdir -p /data && chown 10001:10001 /data
COPY ui ./ui
COPY memory_browser.py identity.py migration.py schema.surql oauth_service.py accounts.py auth.py common.py documents.py engine.py jobs.py service.py store.py transport.py ./
USER 10001:10001
EXPOSE 8080
CMD ["uvicorn","service:app","--host","0.0.0.0","--port","8080","--no-proxy-headers"]

FROM python:3.13-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY data data
COPY web web
RUN useradd --system genie && chown genie /srv
USER genie
ENV ENVIRONMENT=production PYTHONUNBUFFERED=1
# One worker, on purpose: the chat locks and rate limits live in memory. The proxy headers give the real client address.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]

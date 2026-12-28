FROM python:3.13-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY scripts ./scripts
RUN useradd --system app && mkdir /data && chown app /data
ENV DATA_DIR=/data PORT=8000
USER app
EXPOSE 8000
# one process: rate limits are kept in memory and SQLite has a single writer
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]

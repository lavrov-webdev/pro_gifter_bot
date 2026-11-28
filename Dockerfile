FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATABASE_PATH=/data/santa.sqlite3
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --uid 10001 --no-create-home santa \
    && install -d -o santa -g santa -m 700 /data
COPY santa/ santa/
USER santa
HEALTHCHECK --interval=10s --timeout=3s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import os,time; assert time.time()-os.stat('/tmp/santa-poll').st_mtime < 60"]
CMD ["python", "-m", "santa"]

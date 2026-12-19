FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -u 10001 -m framebell && mkdir /data && chown framebell /data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY docs docs
COPY media.py server.py ./
ARG LOCAL_PRO_EMAIL_SHA256=""
ENV LOCAL_PRO_EMAIL_SHA256=${LOCAL_PRO_EMAIL_SHA256}
ENV DATABASE=/data/framebell.sqlite
USER framebell
EXPOSE 8000
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000", "--limit-concurrency", "6"]

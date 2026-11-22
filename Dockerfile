# fileList in a container: the Flask app and the job worker, started by
# the same ./start launcher used on bare metal.
#
# Configuration is NOT baked into the image. At run time, mount:
#   - your users.json over /app/users.json (read-only is fine)
#   - your directories.json anywhere and point FILELIST_CONFIG at it
#   - the folders your directories.json manages, at the same paths
#   - a volume at /data for job state (or set JOB_DATA_DIR yourself)
#
# Example:
#   docker build -t filelist .
#   docker run -d -p 8081:8081 \
#     -v $PWD/users.json:/app/users.json:ro \
#     -v $PWD/directories.json:/config/directories.json:ro \
#     -v /srv/filelist:/srv/filelist \
#     -v filelist-data:/data \
#     -e FILELIST_CONFIG=/config/directories.json \
#     -e FLASK_SECRET_KEY=change-me \
#     filelist
FROM python:3.12-slim

# rsync + the OpenSSH client are remote-copy prerequisites (INSTALL.md);
# ffmpeg enables video conversion. ca-certificates is for pip at build.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        rsync openssh-client ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

ENV HOST=0.0.0.0 \
    PORT=8081 \
    PYTHON_BIN=python3 \
    JOB_DATA_DIR=/data/jobs \
    FILELIST_OPERATION_LOG=/data/operations.sqlite3

EXPOSE 8081
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8081/health', timeout=4)"

CMD ["bash", "start"]

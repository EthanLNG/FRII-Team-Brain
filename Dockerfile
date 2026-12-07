FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends git openssh-client ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
# The server runs as a user that can't write here, so compile the bytecode now, not on every cold start.
RUN python -m compileall -q app

ENV PYTHONUNBUFFERED=1 REPO_DIR=/tmp/team-brain-repo
RUN useradd --create-home --uid 10001 brain
USER brain

CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers --forwarded-allow-ips='*' --no-access-log"]

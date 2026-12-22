FROM python:3.13-slim

# Set by CI from the git tag (vX.Y.Z -> X.Y.Z) or commit (sha-xxxxxxx); shown in /healthz and the UI footer
ARG MORNING_TIMES_VERSION=0.0.0-dev

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CONFIG_PATH=/app/config.yaml \
    MORNING_TIMES_VERSION=${MORNING_TIMES_VERSION}

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py config.yaml seed.yaml alembic.ini ./
COPY migrations ./migrations
COPY src ./src

USER 1000:1000
EXPOSE 8080
CMD ["python", "main.py"]

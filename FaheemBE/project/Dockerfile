FROM python:3.13-slim-bookworm

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv/faheem

RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-noto-core libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 postgresql-client \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip pip install --timeout=60 -r requirements.txt WeasyPrint==70.0 \
    && groupadd --system --gid 1000 faheem \
    && useradd --system --uid 1000 --gid faheem faheem \
    && install -d -m 0700 -o faheem -g faheem /srv/faheem/var/private
COPY . .

ENV WEB_CONCURRENCY=3
USER faheem
EXPOSE 8000
CMD ["gunicorn", "project.wsgi:application", "--bind=0.0.0.0:8000", "--timeout=45"]

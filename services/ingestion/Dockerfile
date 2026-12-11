FROM python:3.13-slim-bookworm
WORKDIR /service
COPY ingestion/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY ingestion/extractor.py ingestion/server.py ./
COPY service_auth.py services/service_auth.py
USER 65532:65532
ENV PYTHONDONTWRITEBYTECODE=1
CMD ["python", "server.py"]

FROM python:3.13-slim-bookworm
WORKDIR /service
COPY phone_verifier/server.py .
USER 65532:65532
ENV PYTHONDONTWRITEBYTECODE=1
CMD ["python", "server.py"]

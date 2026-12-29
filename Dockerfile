# The online demo: three simulated homes and the dashboard. The real system runs on a Raspberry Pi (deploy/README.md).
FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir -e .
COPY config ./config
COPY results ./results
RUN useradd --create-home demo && mkdir data && chown demo data
USER demo
ENV PYTHONUNBUFFERED=1 COPILOT_CLOCK=trusted
CMD ["sh", "-c", "exec python -m copilot.dev up --boards --host 0.0.0.0 --port ${PORT:-8000}"]

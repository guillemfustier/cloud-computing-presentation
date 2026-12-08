FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir --root-user-action=ignore --disable-pip-version-check .

ENV SIM_ENVIRONMENTS_DIR=/app/environments \
    SIM_DATABASE_URL=sqlite:////app/data/orchestrator.db \
    PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["uvicorn", "orchestrator.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

FROM python:3.11-slim

# Slow or unstable connection: long timeout and many retries for pip.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=100 \
    PIP_RETRIES=10

WORKDIR /app

COPY requirements.txt .
# The BuildKit cache keeps every wheel already downloaded, even when the build fails:
# running the build again resumes instead of downloading everything from scratch.
RUN --mount=type=cache,target=/root/.cache/pip pip install -r requirements.txt

COPY *.py ./
COPY skills_seed/ ./skills_seed/

EXPOSE 8000

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
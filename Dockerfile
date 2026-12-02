FROM python:3.11-slim
WORKDIR /app
ENV PYTHONPATH=/app/src PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY src ./src
COPY tests ./tests
COPY configs ./configs
COPY sample_data ./sample_data
COPY pyproject.toml .
RUN mkdir /app/state && chown 65532:65532 /app/state
USER 65532:65532
EXPOSE 8000
CMD ["python3", "-m", "shoreadopt", "serve", "--host", "0.0.0.0", "--port", "8000"]

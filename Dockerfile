FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN useradd --create-home --uid 1000 botuser \
    && mkdir -p /app /data \
    && chown -R botuser:botuser /app /data

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=botuser:botuser bot ./bot

USER botuser

EXPOSE 8090

CMD ["python", "-m", "bot"]

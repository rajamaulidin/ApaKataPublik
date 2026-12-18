FROM python:3.12-slim AS model-exporter

ARG EXPORT_MODEL=true
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /build
COPY scripts/export_onnx_model.py /build/scripts/export_onnx_model.py

RUN mkdir -p /model_cache \
    && if [ "$EXPORT_MODEL" = "true" ]; then \
        pip install --no-cache-dir --default-timeout=300 --retries=5 \
            --extra-index-url https://download.pytorch.org/whl/cpu \
            "torch==2.6.0+cpu" "transformers==4.48.3" "optimum[onnxruntime]==1.24.0" \
        && python /build/scripts/export_onnx_model.py \
            --model-id w11wo/indonesian-roberta-base-sentiment-classifier \
            --output-dir /model_cache; \
    fi


FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SENTIMENT_MODEL_DIR=/app/model_cache

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq-dev \
    gcc \
    fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt /app/
RUN pip install --no-cache-dir --default-timeout=300 --retries=5 -r requirements.txt

COPY . /app/
COPY --from=model-exporter /model_cache /app/model_cache

RUN groupadd -r appuser && useradd -r -g appuser -m appuser \
    && mkdir -p /app/model_cache /app/private_storage /app/staticfiles \
    && chown -R appuser:appuser /app/private_storage /app/staticfiles

USER appuser

EXPOSE 8000

CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2", "--threads", "4", "--timeout", "45"]

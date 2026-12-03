FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/models/huggingface \
    HF_HUB_DISABLE_XET=1 \
    HF_HUB_DOWNLOAD_TIMEOUT=300

RUN apt-get -o Acquire::Retries=10 update \
    && apt-get -o Acquire::Retries=10 -o Acquire::http::Timeout=60 install -y --no-install-recommends \
    ca-certificates \
    curl \
    fonts-dejavu-core \
    fonts-liberation \
    fonts-noto-core \
    ghostscript \
    libmagic1 \
    libreoffice-calc \
    libreoffice-core \
    libreoffice-writer \
    p7zip-full \
    poppler-utils \
    qpdf \
    tesseract-ocr \
    tesseract-ocr-eng \
    tesseract-ocr-rus \
    unpaper \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements-runtime.txt /app/

RUN pip install --upgrade pip \
    && pip install --index-url https://download.pytorch.org/whl/cpu \
        "torch==2.12.1+cpu" "torchvision==0.27.1+cpu" \
    && pip install -r requirements-runtime.txt \
    && useradd --create-home --uid 10001 app \
    && mkdir -p /data /models/huggingface \
    && chown -R app:app /app /data /models

RUN chmod -R a+rwX /usr/local/lib/python3.12/site-packages/rapidocr/models

COPY pyproject.toml README.md /app/
COPY src /app/src
RUN pip install --no-deps . && chown -R app:app /app

USER app

EXPOSE 8080
CMD ["uvicorn", "tender_parser.main:app", "--host", "0.0.0.0", "--port", "8080"]


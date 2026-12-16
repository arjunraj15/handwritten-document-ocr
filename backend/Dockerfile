FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True

# libgomp/libgl/libglib are runtime needs of paddle + opencv
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 1000 app \
    && mkdir -p /data/uploads /srv \
    && chown -R app:app /data /srv

WORKDIR /srv

COPY requirements.txt requirements-dev.txt ./
RUN pip install -r requirements.txt -r requirements-dev.txt

# Model cache dir must exist and be app-owned so the named volume inherits that ownership.
# (Placed after pip install on purpose: keeps the large dependency layer cached.)
RUN mkdir -p /home/app/.paddlex && chown -R app:app /home/app

COPY --chown=app:app . .

USER app
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

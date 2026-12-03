# Imagem-base fixada por digest: a tag python:3.13-slim pode mudar sem aviso.
FROM python:3.13-slim@sha256:7249d5587b78209a006dc4a3b5340678f84ea729239193aa559962cd8c1fce50

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Tesseract + dicionário de português para o OCR de imagens e PDFs digitalizados.
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-por \
 && apt-get dist-upgrade -y --no-install-recommends \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 1000 appuser

WORKDIR /app

# Lock com hashes: pip recusa qualquer artefato diferente do registrado.
COPY requirements.lock.txt .
RUN python -m pip install --no-cache-dir --require-hashes -r requirements.lock.txt

# Código explícito: somente os módulos usados pela API entram na imagem.
COPY api.py auditoria.py campos.py censura.py conhecimento_lgpd.py detector.py \
     dominios.py ia_contexto.py layout.py ocr.py ocr_posicoes.py perfis.py prazo.py \
     presidio_detector.py regex_parser.py saude.py test_api.py ./
COPY knowledge/lgpd.json ./knowledge/lgpd.json
COPY config/ocr.json ./config/ocr.json

RUN chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/saude')"

CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8000"]

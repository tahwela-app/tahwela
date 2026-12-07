FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-writer libreoffice-calc ghostscript tesseract-ocr tesseract-ocr-ara tesseract-ocr-eng fonts-noto-core fonts-dejavu && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd -m u && chown -R u /app
USER u
ENV PORT=7860
CMD gunicorn -b 0.0.0.0:$PORT -w 2 --timeout 400 app:app

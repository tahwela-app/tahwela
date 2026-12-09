FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-writer libreoffice-calc libreoffice-impress libredwg-tools ghostscript tesseract-ocr tesseract-ocr-ara tesseract-ocr-eng fonts-noto-core fonts-dejavu && rm -rf /var/lib/apt/lists/*
ADD https://github.com/tesseract-ocr/tessdata_best/raw/main/ara.traineddata /usr/share/tesseract-ocr/5/tessdata/ara.traineddata
RUN chmod 644 /usr/share/tesseract-ocr/5/tessdata/ara.traineddata
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd -m u && chown -R u /app
USER u
ENV PORT=7860
CMD gunicorn -b 0.0.0.0:$PORT -w 1 --threads 2 --timeout 600 app:app

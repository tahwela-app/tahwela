FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-writer libreoffice-calc ghostscript tesseract-ocr tesseract-ocr-ara tesseract-ocr-eng fonts-noto-core fonts-dejavu && rm -rf /var/lib/apt/lists/*
ADD https://github.com/tesseract-ocr/tessdata_fast/raw/main/ara.traineddata /usr/share/tesseract-ocr/5/tessdata/ara.traineddata
RUN chmod 644 /usr/share/tesseract-ocr/5/tessdata/ara.traineddata
ADD https://github.com/tesseract-ocr/tessdata_best/raw/main/ara.traineddata /opt/best/ara.traineddata
ADD https://github.com/tesseract-ocr/tessdata/raw/main/ara.traineddata /opt/orig/ara.traineddata
RUN chmod 755 /opt/best /opt/orig && chmod 644 /opt/best/ara.traineddata /opt/orig/ara.traineddata
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd -m u && chown -R u /app
USER u
ENV PORT=7860
CMD gunicorn -b 0.0.0.0:$PORT -w 2 --timeout 400 app:app

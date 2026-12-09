FROM python:3.11-slim AS libredwg
RUN apt-get update && apt-get install -y --no-install-recommends build-essential curl xz-utils ca-certificates pkg-config && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL https://ftp.gnu.org/gnu/libredwg/libredwg-0.15.tar.xz | tar xJ -C /tmp \
 && cd /tmp/libredwg-0.15 && ./configure --disable-bindings --disable-shared >/dev/null \
 && make -j"$(nproc)" -s && make install -s

FROM python:3.11-slim
COPY --from=libredwg /usr/local/bin/dwg2dxf /usr/local/bin/dwg2dxf
COPY --from=libredwg /usr/local/bin/dxf2dwg /usr/local/bin/dxf2dwg
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-writer libreoffice-calc libreoffice-impress ghostscript tesseract-ocr tesseract-ocr-ara tesseract-ocr-eng fonts-noto-core fonts-dejavu && rm -rf /var/lib/apt/lists/*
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

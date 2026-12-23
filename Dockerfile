FROM python:3.12-slim AS python
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# ONNX Runtime reports its use to Microsoft unless told not to
ENV ORT_DISABLE_TELEMETRY=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# The text model for the search over past incidents, 90 MB, Apache 2.0 license. It
# is fetched once, here. The checksums make sure it is the one that was measured.
ADD --chmod=755 --checksum=sha256:6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452 \
    https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/1110a243fdf4706b3f48f1d95db1a4f5529b4d41/onnx/model.onnx /models/all-MiniLM-L6-v2/
ADD --chmod=755 --checksum=sha256:be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037 \
    https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/1110a243fdf4706b3f48f1d95db1a4f5529b4d41/tokenizer.json /models/all-MiniLM-L6-v2/
COPY contracts contracts
COPY services services
COPY tests tests
COPY tools/claude_worker.py tools/
COPY pyproject.toml .

FROM node:24-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web .
RUN npm run build

FROM python AS site
COPY --from=web /web/dist web/dist

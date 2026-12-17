# Use official lightweight Python image
FROM python:3.12-slim

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    DEBIAN_FRONTEND=noninteractive \
    PORT=7860

# Install system dependencies including FFmpeg and Tesseract OCR
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    tesseract-ocr \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Set working directory
WORKDIR /app

# Set up non-root user 1000 for Hugging Face Spaces compatibility
RUN useradd -m -u 1000 user && \
    mkdir -p /app/temp_media /tmp/sonic_temp && \
    chmod -R 777 /app/temp_media /tmp/sonic_temp

# Copy requirements and install
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application files
COPY backend/ backend/
COPY frontend/ frontend/
RUN chown -R user:user /app

USER user

# Expose port (Hugging Face default 7860)
EXPOSE 7860

# Start server
CMD ["sh", "-c", "uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-7860}"]

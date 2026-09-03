# ==========================================
# Dockerfile for Telegram Store Bot & Web Panel
# ==========================================
FROM python:3.12-slim

# Prevent Python from writing .pyc and buffer stdout/stderr
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application source code
COPY . .

# Create necessary directories
RUN mkdir -p /app/data /app/uploads/products /app/uploads/receipts

# Expose web panel port
EXPOSE 8000

# Default entrypoint
CMD ["python", "main.py"]

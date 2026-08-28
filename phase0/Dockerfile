FROM python:3.13-slim

# ffmpeg provides both ffmpeg and ffprobe on Debian.
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py run.py ./
COPY src/ ./src/
COPY web/ ./web/

# Clips/plots/logs persist here — mount a volume over it (see docker-compose.yml).
RUN mkdir -p /app/output

EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]

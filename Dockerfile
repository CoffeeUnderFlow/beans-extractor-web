FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd -m beans
USER beans
ENV PYTHONUNBUFFERED=1
# one worker only: the queue and tasks live in memory
CMD gunicorn -w 1 --threads 8 --timeout 120 --keep-alive 120 -b 0.0.0.0:${PORT:-10000} app:app

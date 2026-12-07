FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir websockets==15.0.1
WORKDIR /app
COPY bridge.py /app/bridge.py
CMD ["python", "-u", "/app/bridge.py"]


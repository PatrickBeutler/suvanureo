FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

ENV PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    TZ=Europe/Zurich

EXPOSE 8000
CMD ["python", "server.py"]

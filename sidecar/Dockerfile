FROM python:3.12-slim
RUN pip install --no-cache-dir mutagen
WORKDIR /app
COPY daemon.py fix_meta.py /app/
CMD ["python3", "/app/daemon.py"]

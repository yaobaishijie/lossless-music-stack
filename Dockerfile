FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir aioslsk mutagen
COPY app/ /app/
EXPOSE 8687
CMD ["python3", "main.py"]

RUN chmod -R a+rX /app

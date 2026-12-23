FROM python:3.12-slim
WORKDIR /app
COPY app.py .
RUN useradd -m app && mkdir -p /app/data && chown -R app /app
USER app
ENV PORT=8080 DATA_FILE=/app/data/assets.json
EXPOSE 8080
VOLUME ["/app/data"]
HEALTHCHECK --interval=30s --timeout=5s CMD python3 -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8080/healthz')"
CMD ["python3", "app.py"]

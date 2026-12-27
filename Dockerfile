FROM python:3.13-slim
# gzip and mawk ship with Debian and do the heavy lifting in the backlink scan.
RUN command -v gzip mawk >/dev/null && useradd --uid 10001 --create-home app && install -d -o app -g app -m 700 /data
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
# Nothing in the container can raise its own privileges.
RUN find / -xdev -type f -perm /6000 -exec chmod a-s {} +
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATA_DIR=/data
USER app
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8080/healthz', timeout=4)"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]

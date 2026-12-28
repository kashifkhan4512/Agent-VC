# One image for a normal PC server (x86) and for Oracle's free Arm server.
FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 VC_MODE=live VC_DATA_DIR=/data
WORKDIR /app
COPY pyproject.toml constraints.txt README.md ./
COPY src ./src
RUN pip install --no-cache-dir -c constraints.txt -e . && useradd --uid 10001 --create-home vc && mkdir /data && chown vc /data
COPY config ./config
COPY schema ./schema
COPY samples ./samples
USER vc
VOLUME /data
EXPOSE 8765
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s CMD python -c "import urllib.request as u; u.urlopen(u.Request('http://127.0.0.1:8765/health'))"
CMD ["vc", "host"]

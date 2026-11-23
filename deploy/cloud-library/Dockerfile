FROM python:3.12-slim
WORKDIR /app
COPY cloud_server.py cloud_protocol.py cloud_memory_protocol.py module_scripts.py ./
RUN useradd --uid 10001 --create-home library && mkdir /data && chown library:library /data
USER library
EXPOSE 8848
VOLUME ["/data"]
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8848/health',timeout=3)"
CMD ["python","cloud_server.py","--host","0.0.0.0","--port","8848","--data","/data/library.sqlite3"]

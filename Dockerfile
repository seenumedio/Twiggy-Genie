FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TWIGGY_DB=/state/twiggy.sqlite3 PORT=8000
WORKDIR /app
COPY requirements.lock .
RUN python -m pip install --no-cache-dir --disable-pip-version-check -r requirements.lock \
    && useradd --create-home --uid 10001 twiggy \
    && mkdir /state && chown twiggy:twiggy /state
COPY genie/ genie/
COPY data/ data/
COPY web/ web/
COPY scripts/ scripts/
USER twiggy
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ['PORT']+'/health',timeout=3)"
CMD ["sh","-c","exec python -m uvicorn genie.app:app --host 0.0.0.0 --port \"$PORT\" --workers 1"]

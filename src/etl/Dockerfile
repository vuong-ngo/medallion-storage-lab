FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt \
    && python3 -c "import duckdb; con = duckdb.connect(); con.execute('INSTALL httpfs')"

COPY . /app/src/etl

ENV PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1

CMD ["python3", "-m", "etl.run_medallion"]

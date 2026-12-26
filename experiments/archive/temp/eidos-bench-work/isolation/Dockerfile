FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-psycopg2 python3-psutil libicu72 libssl3 libsqlite3-dev ca-certificates procps && rm -rf /var/lib/apt/lists/*
COPY app/ /app/
COPY duckdb/duckdb /app/duckdb
COPY ops.py /app/ops.py
RUN chmod +x /app/eidos-cs /app/duckdb
ENV DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_EnableDiagnostics=0
WORKDIR /app


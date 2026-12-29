# Runs model-written code and the scorer without network, keys or host files.
FROM debian:trixie-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        python3 python3-openpyxl python3-pandas python3-tqdm libreoffice-calc-nogui \
    && rm -rf /var/lib/apt/lists/*
COPY runner.py evaluation.py /opt/
USER nobody
ENTRYPOINT ["python3", "-I", "/opt/runner.py"]

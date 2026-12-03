FROM python:3.12.12-slim-bookworm@sha256:593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c AS build
RUN apt-get update && apt-get install -y --no-install-recommends cmake g++ make \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /source
COPY requirements.txt CMakeLists.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY src/ src/
COPY third_party/ third_party/
COPY tests/ tests/
RUN cmake -S . -B /build -DCMAKE_BUILD_TYPE=Release \
    && cmake --build /build --target campaign-ledger campaign-ledger-http --parallel 2

FROM python:3.12.12-slim-bookworm@sha256:593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c
RUN apt-get update && apt-get install -y --no-install-recommends libstdc++6 \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir /data && chown 65532:65532 /data
COPY --from=build /build/campaign-ledger /build/campaign-ledger-http /usr/local/bin/
COPY scripts/backup.py /opt/campaign-ledger/backup.py
USER 65532:65532
ENTRYPOINT ["campaign-ledger-http"]
CMD ["--dir", "/data"]

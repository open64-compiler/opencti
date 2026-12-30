FROM ubuntu:24.04 AS prepared
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 gcc libc6-dev make diffutils procps openjdk-17-jdk-headless \
    && rm -rf /var/lib/apt/lists/*
COPY qualify-runtime.py /tmp/cti-image-preparation.py
RUN CTI_IMAGE_BUILD=intermediate python3 -IB /tmp/cti-image-preparation.py --prepare && rm /tmp/cti-image-preparation.py

FROM scratch
COPY --from=prepared / /
ENV PATH=/usr/bin:/bin HOME=/tmp LC_ALL=C
USER 65534:65534

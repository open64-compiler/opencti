FROM ubuntu:24.04 AS prepared
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc libc6-dev openjdk-17-jdk-headless python3 \
    && rm -rf /var/lib/apt/lists/*
COPY qualify-runtime.py /tmp/cti-image-preparation.py
RUN CTI_IMAGE_BUILD=intermediate /usr/bin/python3 -IB /tmp/cti-image-preparation.py --prepare \
    && rm /tmp/cti-image-preparation.py

FROM scratch
COPY --from=prepared / /
RUN --mount=type=bind,source=qualify-runtime.py,target=/audit.py /usr/bin/python3 -IB /audit.py
WORKDIR /src
ENTRYPOINT ["/usr/bin/python3", "-B", "/src/validation/dtm-native-pilot/check.py"]

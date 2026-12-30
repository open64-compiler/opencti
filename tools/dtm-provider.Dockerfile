# A local ARM64 compiler is a separate, pinned image. This image only schedules it.
ARG JAVA_IMAGE=ubuntu:24.04
FROM ${JAVA_IMAGE} AS build
ARG INSTALL_JAVA=1
RUN if [ "$INSTALL_JAVA" = 1 ]; then \
      apt-get update && apt-get install -y --no-install-recommends openjdk-17-jdk-headless python3 && \
      rm -rf /var/lib/apt/lists/*; \
    fi
WORKDIR /opt/opencti-dtm
COPY dtm/src/*.java ./src/
RUN javac -d classes src/*.java && rm -rf src
COPY dtm/conf/dTM_conf.xml dtm/conf/dTM_conf.xml
COPY tools/dtm-provider-worker dtm/bin/dtm-native-worker
COPY cti/*.py cti/
COPY cti/adapters/*.py cti/adapters/
COPY cti/backends/*.py cti/backends/
COPY tools/qualify-runtime.py /tmp/cti-image-preparation.py
RUN CTI_IMAGE_BUILD=intermediate /usr/bin/python3 -IB /tmp/cti-image-preparation.py --prepare && rm /tmp/cti-image-preparation.py
FROM scratch
COPY --from=build / /
WORKDIR /opt/opencti-dtm
ENV PATH=/usr/local/bin:/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1
ENTRYPOINT ["/usr/bin/python3", "-B", "-m", "cti.dtm_scheduler", "serve"]

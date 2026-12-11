# A local ARM64 compiler is a separate, pinned image. This image only schedules it.
ARG JAVA_IMAGE=ubuntu:24.04
FROM ${JAVA_IMAGE} AS build
ARG INSTALL_JAVA=1
RUN if [ "$INSTALL_JAVA" = 1 ]; then \
      apt-get update && apt-get install -y --no-install-recommends openjdk-17-jdk-headless python3 && \
      rm -rf /var/lib/apt/lists/*; \
    fi \
    && find / -xdev \( -type f -o -type l \) \
       \( -iname "*.pl" -o -iname "*.pm" -o -name "perl" -o -name "perl5.*" -o -name "libperl.so*" \) -delete \
    && ! command -v perl
WORKDIR /opt/opencti-dtm
COPY dtm/src/*.java ./src/
RUN javac -d classes src/*.java && rm -rf src
COPY dtm/conf/dTM_conf.xml dtm/conf/dTM_conf.xml
COPY tools/dtm-provider-worker dtm/bin/dtm-native-worker
COPY cti/*.py cti/
COPY cti/adapters/*.py cti/adapters/
COPY cti/backends/*.py cti/backends/
FROM scratch
COPY --from=build / /
WORKDIR /opt/opencti-dtm
ENV PATH=/usr/local/bin:/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1
ENTRYPOINT ["/usr/bin/python3", "-B", "-m", "cti.dtm_scheduler", "serve"]

ARG OPEN64_IMAGE=opencti-revision-pilot:open64-amd64
FROM ${OPEN64_IMAGE} AS prepared
USER root
ARG COMPILER=/opt/open64/bin/opencc
COPY qualify-runtime.py /tmp/cti-image-preparation.py
RUN rm -rf /opt/cti /var/cache/apt/archives/* \
    && CTI_IMAGE_BUILD=intermediate python3 -IB /tmp/cti-image-preparation.py --prepare \
    && rm /tmp/cti-image-preparation.py \
    && test ! -e /opt/cti/bin/TM.py \
    && python3 --version \
    && test -x "$COMPILER"

FROM scratch
COPY --from=prepared / /
ENV PATH=/opt/open64/bin:/usr/local/bin:/usr/bin:/bin LC_ALL=C

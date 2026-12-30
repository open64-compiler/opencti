ARG OPEN64_IMAGE
FROM ${OPEN64_IMAGE} AS prepared
USER root
RUN rm -rf /opt/cti /var/cache/apt/archives/*
COPY qualify-runtime.py /tmp/cti-image-preparation.py
RUN CTI_IMAGE_BUILD=intermediate /usr/bin/python3 -IB /tmp/cti-image-preparation.py --prepare \
    && rm /tmp/cti-image-preparation.py

FROM scratch
COPY --from=prepared / /
RUN --mount=type=bind,source=qualify-runtime.py,target=/audit.py /usr/bin/python3 -IB /audit.py
ENV PATH=/opt/open64/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
WORKDIR /capture

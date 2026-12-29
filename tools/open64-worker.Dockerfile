ARG BASE_IMAGE=ubuntu:20.04
FROM ${BASE_IMAGE}

RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    bash ksh gcc g++ binutils make cpio libxml2 procps time file python3 ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && ln -sf /bin/bash /bin/sh
ADD framework.tar.gz /opt/cti/
COPY configure_deployment.py /opt/phase0/configure_deployment.py
RUN mkdir -p /tmp/dTM && python3 /opt/phase0/configure_deployment.py
ENV CTI_HOME=/opt/cti CTI_SHELL=/bin/bash

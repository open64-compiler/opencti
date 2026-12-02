ARG OPEN64_IMAGE
FROM ${OPEN64_IMAGE}
USER root
# This derivative is a qualification control for the native paths.
RUN rm -f /usr/bin/perl /usr/bin/perl5.* /usr/local/bin/perl \
    && rm -rf /opt/cti \
    && ! command -v perl

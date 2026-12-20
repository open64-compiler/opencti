# Overlay an existing, locally pinned Open64 RV64 worker. No packages are downloaded.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
COPY --chmod=0755 open64-rvcc /usr/local/bin/open64-rvcc

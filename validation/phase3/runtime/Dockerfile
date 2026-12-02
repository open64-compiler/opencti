ARG OPEN64_IMAGE=opencti-revision-pilot:open64-amd64
FROM ${OPEN64_IMAGE}
RUN test -x /usr/bin/make && ln -sfn make /usr/bin/gmake && /usr/bin/gmake --version

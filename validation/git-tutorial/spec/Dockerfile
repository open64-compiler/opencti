# A synthetic site installation. The runner appends the tutorial's config setup.
ARG WORKER=opencti:git-tutorial-arm64
FROM ${WORKER}
COPY guards.py /opt/site/guards.py
COPY --chmod=755 prep /opt/site/bin/prep
COPY --chmod=755 mock.py /opt/site/bin/cpu2017-case
RUN mkdir -p /opt/cpu2017/config && \
    echo 'include=.flags' > /opt/cpu2017/config/site.cfg && \
    echo '-O0' > /opt/cpu2017/config/.flags

# Match the Docker client pinned by the native release gate.
FROM docker@sha256:625d9431a9f54c5a2bc90f24f0e1c3d55b1349fd857dd85035f98c2c9acbdd4d
RUN apk add --no-cache bash curl perl-utils python3 tar \
    && command -v shasum
WORKDIR /checkout
ENTRYPOINT ["/bin/bash", "-ec"]
CMD ["tar --no-same-owner -xf - && python3 -B validation/git-tutorial/test_check.py -v && exec python3 -Bu validation/git-tutorial/check.py"]

# Match the Docker client pinned by the native release gate.
FROM docker@sha256:625d9431a9f54c5a2bc90f24f0e1c3d55b1349fd857dd85035f98c2c9acbdd4d
RUN apk add --no-cache bash chromium curl font-dejavu nodejs npm perl-utils python3 tar \
    && command -v shasum && command -v chromium
# Use the dashboard's locked Playwright version with Alpine's ARM64 Chromium.
COPY package.json package-lock.json /opt/browser/
RUN npm ci --prefix /opt/browser --ignore-scripts --no-fund --no-audit --omit=optional
ENV NODE_PATH=/opt/browser/node_modules CTI_CHROME_PATH=/usr/bin/chromium
WORKDIR /checkout
ENTRYPOINT ["/bin/bash", "-ec"]
CMD ["tar --no-same-owner -xf - && python3 -B validation/git-tutorial/test_check.py -v && python3 -Bu validation/git-tutorial/check.py && exec python3 -Bu validation/git-tutorial/check.py --dashboard"]

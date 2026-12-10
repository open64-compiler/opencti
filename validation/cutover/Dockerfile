FROM ubuntu:24.04
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 make gcc-riscv64-linux-gnu libc6-dev-riscv64-cross \
    && rm -rf /var/lib/apt/lists/*

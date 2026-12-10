FROM ubuntu:24.04
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc libc6-dev openjdk-17-jdk-headless python3 \
    && rm -rf /var/lib/apt/lists/* \
    && rm -f /usr/bin/perl /usr/bin/perl5.*
WORKDIR /src
ENTRYPOINT ["/usr/bin/python3", "-B", "/src/validation/dtm-native-pilot/check.py"]

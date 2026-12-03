ARG OPEN64_IMAGE=opencti-revision-pilot:open64-amd64
FROM ${OPEN64_IMAGE} AS prepared
USER root
ARG COMPILER=/opt/open64/bin/opencc
RUN rm -rf /opt/cti /usr/bin/perl /usr/bin/perl5.* /usr/local/bin/perl \
      /usr/share/perl /usr/share/perl5 /usr/lib/*/perl /usr/lib/*/perl-base /usr/lib/*/perl5 \
      /usr/lib/*/libperl.so* /usr/local/share/perl /usr/local/lib/perl* \
      /var/lib/apt/lists/* /var/cache/apt/archives/* \
    && find / -xdev \( -type f -o -type l \) \
      \( -iname "*.pl" -o -iname "*.pm" -o -name perl -o -name "libperl.so*" \) -delete \
    && ! command -v perl \
    && test ! -e /opt/cti/bin/TM.pl \
    && python3 --version \
    && test -x "$COMPILER"

FROM scratch
COPY --from=prepared / /
ENV PATH=/opt/open64/bin:/usr/local/bin:/usr/bin:/bin LC_ALL=C

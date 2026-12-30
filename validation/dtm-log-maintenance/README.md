# dTM log maintenance

Run rotation against fixed log and backup contents in disposable directories. The checks cover gaps, limits, live descriptors, rotation errors and overlapping requests.

```sh
python3 -B validation/dtm-log-maintenance/check.py
```

To check the compiled Java maintenance invocation in Linux without Perl, use the dTM validation image. The check initializes a disposable dTM XML configuration, compiles the production Java sources, and invokes the same method as the hourly scheduler. It uses a sparse file at the default threshold and a private configuration and installation path with spaces.

```sh
docker build -t opencti:dtm-native-pilot -f validation/dtm-native-pilot/Dockerfile tools
docker run --rm --pull=never --network none --read-only --tmpfs /tmp:rw,exec,nosuid \
  --mount "type=bind,source=$(pwd -P),target=/src,readonly" \
  --entrypoint /usr/bin/python3 opencti:dtm-native-pilot \
  -B /src/validation/dtm-log-maintenance/check.py --java-only
```

[Classic parity evidence](parity.json) · [Perl-free Java invocation evidence](java.json)

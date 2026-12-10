# dTM log maintenance

The parity check runs the original Perl command and the Python command on independent disposable copies. It compares backup contents and modes, confirms an open append descriptor still addresses the current log, and verifies the size boundary, gaps in the numbered history, and missing logs.

```sh
python3 -B validation/dtm-log-maintenance/check.py
```

To check the compiled Java maintenance invocation in Linux without Perl, use the dTM validation image. The check initializes a disposable dTM XML configuration, compiles the production Java sources, and invokes the same method as the hourly scheduler. It uses a sparse file at the default threshold and a private configuration and installation path with spaces.

```sh
docker build -t opencti:dtm-native-pilot validation/dtm-native-pilot
docker run --rm --pull=never --network none --read-only --tmpfs /tmp:rw,exec,nosuid \
  --mount "type=bind,source=$(pwd -P),target=/src,readonly" \
  --entrypoint /usr/bin/python3 opencti:dtm-native-pilot \
  -B /src/validation/dtm-log-maintenance/check.py --java-only
```

[Classic parity evidence](parity.json) · [Perl-free Java invocation evidence](java.json)

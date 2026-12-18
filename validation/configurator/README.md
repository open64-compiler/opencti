# Legacy deployment configurator parity

From the repository root, run the isolated comparison with Python 3.9 or newer and a Perl interpreter that can load the legacy CTI modules.

```sh
python3 validation/configurator/check.py
```

The check runs the archived original `configure.pl` and the Python replacement with the same prompt answers, compares every template in the original substitution list, and checks interpreter rewriting, file modes, and default web-link creation. It verifies both the explicit Python interpreter invocation and the executable Python entry point. A Java version probe fixture provides reproducible historical output. To also check a real OpenJDK and the configured Perl schedule and library consumers, use the retained Linux ARM64 dTM image if it is already available locally.

```sh
python3 validation/configurator/check.py --docker-image opencti:dtm-pilot-isolated
```

The [compact results](result.json) record the tested entry points and Docker image. The checks use scratch copies and a temporary home. The original framework, live dashboard configuration, and retained captures stay outside the deployment tree under test.

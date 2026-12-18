"""Read the declarative subset of trusted Classic schedules and Data::Dumper caches.

The grammar accepts literals, assignments, TestInfo records and the bounded
option-list loops shipped with CTI. Executable Perl outside that grammar is
handled by the separately retained Classic compatibility entry points.
"""
from dataclasses import dataclass, field
from pathlib import Path
import os
import re


class UnsupportedClassic(ValueError):
    pass


TOKEN = re.compile(
    r"(?P<space>\s+|\#[^\n]*)|(?P<qw>qw\s*\([^)]*\))|"
    r"(?P<single>'(?:\\.|[^'\\])*')|(?P<double>\"(?:\\.|[^\"\\])*\")|"
    r"(?P<reference>\\@\w+)|(?P<variable>[$@%]\w+)|"
    r"(?P<number>-?\d+(?:\.\d+)?)|(?P<word>[A-Za-z_]\w*(?:::\w+)*)|"
    r"(?P<symbol>=>|->|[{}\[\]();,=])", re.S
)
FIELDS = ("VIEW", "WRKROOT", "DAYS", "MACHINE", "DISTRIBUTED", "OPTIONS", "ACTIONS",
          "WORKDIR", "LOGNAME", "KEY", "CELLCOLOR", "KEYWORDS")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def tokens(text):
    result = []
    pos = 0
    while pos < len(text):
        match = TOKEN.match(text, pos)
        if match is None:
            raise UnsupportedClassic(f"Unsupported Classic syntax at character {pos + 1}")
        if match.lastgroup != "space":
            result.append((match.lastgroup, match[0]))
        pos = match.end()
    return result


def classic_environment(root):
    env = dict(os.environ)
    config = root / "lib/CTI_global.env"
    for line in config.read_text(encoding="latin-1").splitlines():
        if line.lstrip().startswith("#") or not line.strip():
            continue
        key, separator, value = line.partition("=")
        if separator and key not in env:
            env[key] = re.sub(r"\$(?:\{(\w+)\}|(\w+))", lambda match: env.get(match[1] or match[2], ""), value.replace('"', ""))
    if not env.get("CTI_HOME") or "{CONFIGURE_" in env["CTI_HOME"]:
        env["CTI_HOME"] = str(root)
    return env


@dataclass
class Schedule:
    variables: dict = field(default_factory=dict)
    rows: list = field(default_factory=list)


class Reader:
    def __init__(self, items, schedule=None, environment=None):
        self.items = items
        self.index = 0
        self.schedule = schedule or Schedule()
        self.environment = environment or {}

    def peek(self):
        return self.items[self.index][1] if self.index < len(self.items) else None

    def take(self, expected=None):
        if self.index == len(self.items):
            raise UnsupportedClassic("Unexpected end of Classic data")
        kind, value = self.items[self.index]
        if expected is not None and value != expected:
            raise UnsupportedClassic(f"Expected {expected!r}, got {value!r}")
        self.index += 1
        return kind, value

    def accept(self, value):
        if self.peek() == value:
            self.take()
            return True
        return False

    def double_string(self, value):
        pattern = re.compile(r"\\(?:x\{[0-9A-Fa-f]+\}|x[0-9A-Fa-f]{2}|[0-7]{1,3}|.)|\$(?:\{\w+\}|\w+)|@\w+", re.S)

        def substitute(match):
            token = match[0]
            if token.startswith(("$", "@")):
                name = token[0] + token[1:].strip("{}")
                if name not in self.schedule.variables:
                    raise UnsupportedClassic(f"Unresolved schedule variable {name}")
                resolved = self.schedule.variables[name]
                if isinstance(resolved, list):
                    return " ".join(map(str, resolved))
                return "" if resolved is None else str(resolved)
            escaped = token[1:]
            if escaped.startswith("x"):
                try:
                    return chr(int(escaped[1:].strip("{}"), 16))
                except ValueError as error:
                    raise UnsupportedClassic("Unsupported hexadecimal escape") from error
            if re.fullmatch(r"[0-7]+", escaped):
                return chr(int(escaped, 8))
            return {"n": "\n", "r": "\r", "t": "\t", "f": "\f", "b": "\b", "a": "\a", "e": "\x1b"}.get(escaped, escaped)

        # Perl interpolation of complex expressions is beyond this data grammar.
        if re.search(r"(?<!\\)[$@]\w+[\[{]", value):
            raise UnsupportedClassic("Complex interpolation requires the trusted Perl reader")
        return pattern.sub(substitute, value[1:-1])

    def value(self):
        kind, value = self.take()
        if kind == "single":
            return re.sub(r"\\(['\\])", r"\1", value[1:-1])
        if kind == "double":
            return self.double_string(value)
        if kind == "number":
            return float(value) if "." in value else int(value)
        if kind == "qw":
            return value[value.index("(") + 1:-1].split()
        if kind in ("reference", "variable"):
            if value == "$ENV" and self.accept("{"):
                key = self.take()[1] if self.index < len(self.items) and self.items[self.index][0] == "word" else str(self.value())
                self.take("}")
                return self.environment.get(key, "")
            name = value.lstrip("\\")
            if name not in self.schedule.variables:
                raise UnsupportedClassic(f"Unresolved schedule variable {name}")
            return self.schedule.variables[name]
        if value in ("[", "("):
            return self.series("]" if value == "[" else ")")
        if value == "{":
            return self.pairs("}")
        if value == "undef":
            return None
        raise UnsupportedClassic(f"Unsupported Classic value {value!r}")

    def series(self, end):
        values = []
        while self.peek() != end:
            start = self.items[self.index] if self.index < len(self.items) else ("", "")
            item = self.value()
            if start[0] == "qw" or start[0] == "variable" and start[1].startswith("@"):
                if not isinstance(item, list):
                    raise UnsupportedClassic("Expected an array")
                values.extend(item)
            else:
                values.append(item)
            if self.peek() != end:
                self.take(",")
        self.take(end)
        return values

    def pairs(self, end):
        result = {}
        while self.peek() != end:
            if self.index + 1 < len(self.items) and self.items[self.index][0] == "word" and self.items[self.index + 1][1] == "=>":
                key = self.take()[1]
            else:
                key = self.value()
            if not isinstance(key, (str, int, float)):
                raise UnsupportedClassic("Expected scalar hash key")
            self.take("=>")
            result[str(key)] = self.value()
            if self.peek() != end:
                self.take(",")
        self.take(end)
        return result

    def record(self):
        if self.accept("("):
            fields = self.pairs(")")
            self.take(";")
        else:
            fields = self.pairs(";")
        if set(fields) - set(FIELDS):
            raise UnsupportedClassic("Unknown TestInfo field")
        self.schedule.rows.append({**dict.fromkeys(FIELDS, ""), **fields})

    def loop(self):
        self.take("for")
        self.accept("my")
        kind, variable = self.take()
        if kind != "variable" or not variable.startswith("$"):
            raise UnsupportedClassic("Expected a scalar option variable")
        self.take("(")
        options = self.series(")")
        self.take("{")
        start = self.index
        depth = 1
        while depth:
            kind, value = self.take()
            if kind == "symbol":
                depth += (value == "{") - (value == "}")
        body = self.items[start:self.index - 1]
        existing = dict(self.schedule.variables)
        for option in options:
            self.schedule.variables[variable] = option
            Reader(body, self.schedule, self.environment).statements()
        if variable in existing:
            self.schedule.variables[variable] = existing[variable]
        else:
            self.schedule.variables.pop(variable, None)

    def statements(self):
        while self.peek() is not None:
            if self.accept("use"):
                self.take("TestInfo")
                self.take(";")
            elif self.peek() == "for":
                self.loop()
            elif self.accept("new"):
                self.take("TestInfo")
                self.record()
            elif self.accept("TestInfo"):
                self.take("->")
                self.take("new")
                self.record()
            elif self.accept("1"):
                self.take(";")
            else:
                self.accept("my")
                kind, name = self.take()
                if kind != "variable":
                    raise UnsupportedClassic(f"Unsupported Classic statement {name!r}")
                if self.accept("{"):
                    key = str(self.value())
                    self.take("}")
                    self.take("=")
                    self.schedule.variables.setdefault("%" + name[1:], {})[key] = self.value()
                else:
                    self.take("=")
                    if name.startswith("%"):
                        self.take("(")
                        self.schedule.variables[name] = self.pairs(")")
                    else:
                        self.schedule.variables[name] = self.value()
                self.take(";")
        return self.schedule


def read_schedule(path, environment):
    result = Reader(tokens(path.read_text(encoding="latin-1")), environment=environment).statements()
    if not result.rows:
        raise UnsupportedClassic("No supported TestInfo records in schedule")
    return result


def read_cache(path):
    if not path.exists():
        return {}
    reader = Reader(tokens(path.read_text(encoding="latin-1")))
    reader.take("$Cache_data")
    reader.take("=")
    value = reader.value()
    reader.take(";")
    if reader.peek() is not None or not isinstance(value, dict):
        raise UnsupportedClassic("Expected a single declarative Cache_data hash")
    return value


def perl_literal(value):
    if value is None:
        return "undef"
    if isinstance(value, str):
        if any(ord(ch) > 255 or ch == "\r" for ch in value):
            # Keep the file byte-compatible with Classic Latin-1 caches.
            # Perl and Reader.double_string both decode these literals.
            # Never interpolate $, @, backslashes or quotes from comments.
            return '"' + "".join(
                f"\\x{{{ord(ch):x}}}" if ord(ch) > 255 or ch in '\r\\$@"' else ch
                for ch in value
            ) + '"'
        return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(perl_literal(item) for item in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(perl_literal(key) + " => " + perl_literal(item) for key, item in value.items()) + "}"
    raise ValueError("Unsupported cache value")


def log_path(row, day, field="LOGNAME"):
    text = re.sub(r"(?<=[./])DAY(?=[./]|$)", lambda _: day.lower(), row[field])
    for key, value in (("VIEW", row["VIEW"]), ("OPTIONS", Path(row["OPTIONS"]).name)):
        text = re.sub(r"(?<=[./])" + key + r"(?=[./])", lambda _: value, text, count=1)
    return text


def perl_truth(value):
    return value is not None and value not in ("", "0", 0, False)


def schedule_payload(schedule, path, environment, operator=False):
    variables, fields = schedule.variables, schedule.rows
    if operator:
        return {"rows": fields, "cache_dir": variables.get("$SCHED_Cache_dir"),
                "home": environment["CTI_HOME"], "shell": environment.get("Secure_Shell", "ssh"),
                "cleartool": environment.get("CT", "cleartool")}
    return {"schema": "opencti.classic-schedule/v1", "schedule": str(path),
            "title": variables.get("$SCHED_Title") or "Schedule",
            "defaults": {"old_log": perl_truth(variables.get("$SCHED_old_log")),
                         "show_setup": perl_truth(variables.get("$SCHED_show_setup"))},
            "menu": variables.get("%SCHED_Menu", {}),
            "rows": [{"options": row["OPTIONS"], "view": row["VIEW"], "tag": row["WRKROOT"] or row["VIEW"],
                      "actions": row["ACTIONS"], "color": row["CELLCOLOR"],
                      "logs": {day: log_path(row, day) for day in (*DAYS, "xxx")}}
                     for row in fields]}

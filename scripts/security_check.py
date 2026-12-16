"""Scan the worktree and this branch's history for secrets and unsafe code.

Findings name the file, line, and problem type. They do not print secret values.
History is not rewritten.
"""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

MAX_BYTES = 1_000_000
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico"}

TOKEN_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("api_key", re.compile(r"sk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}")),
    ("aws_access_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("github_token", re.compile(r"(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")),
    ("slack_token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z_-]{35}")),
    ("stripe_key", re.compile(r"(?:sk|rk)_live_[A-Za-z0-9]{16,}")),
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("jwt", re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    (
        "connection_string",
        re.compile(r"(?i)\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp)://[^/\s:@]+:[^/\s@]+@"),
    ),
    ("azure_account_key", re.compile(r"AccountKey=[A-Za-z0-9+/=]{20,}")),
]

ENV_ASSIGNMENT = re.compile(
    r"(?im)^[ \t]*(?:\$[ \t]*)?(?:export[ \t]+)?([A-Z0-9_]*(?:KEY|SECRET|TOKEN|PASSWORD)[A-Z0-9_]*)[ \t]*=[ \t]*([^\s#]+)"
)
QUOTED_ASSIGNMENT = re.compile(
    r"(?i)\b(?:api[_-]?key|secret|token|password|passwd)\b[ \t]*[=:][ \t]*['\"]([^'\"]{8,})['\"]"
)

_HTML_SINK = re.compile(
    "(?i)(?:"
    + "inner"
    + "HTML|outer"
    + "HTML|insert"
    + "AdjacentHTML|document"
    + r"\.write\s*\()"
)
_EVAL_CALL = re.compile(r"(?<![\w.])eval\s*\(")
_EXEC_CALL = re.compile(r"(?<![\w.])exec\s*\(")
_RAW_HTML = re.compile("unsafe_allow_" + r"html\s*=\s*True")
_XSRF_OFF = re.compile("enable" + r"XsrfProtection['\"\s=:]*false", re.IGNORECASE)
_CORS_OFF = re.compile("enable" + r"CORS['\"\s=:]*false", re.IGNORECASE)
_SHELL = re.compile(r"shell\s*=\s*True")
_PR_TARGET = re.compile("pull_request" + "_target")
_WRITE_ALL = re.compile(r"(?m)^permissions:\s*write-all\b")
_CONTENTS_WRITE = re.compile(r"(?m)^[ \t]*contents:\s*write\b")

UNSAFE_CALLS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "html_sink",
        _HTML_SINK,
        "Browser HTML is built from a string.\n"
        "Cause: writing markup from data can run script that was not meant to be code.\n"
        "Fix: set text or use DOM APIs that do not parse HTML. Do not insert user content as HTML.",
    ),
    (
        "eval",
        _EVAL_CALL,
        "A string is executed as Python.\n"
        "Cause: the eval builtin runs whatever text it is given.\n"
        "Fix: parse the value with a specific parser and call a normal function.",
    ),
    (
        "exec",
        _EXEC_CALL,
        "A string is executed as Python.\n"
        "Cause: the exec builtin runs whatever text it is given.\n"
        "Fix: remove it and call a normal function.",
    ),
    (
        "unsafe_html",
        _RAW_HTML,
        "Streamlit is set to render raw HTML.\n"
        "Cause: allowing raw HTML in markdown lets user or model text run script in the browser.\n"
        "Fix: render markdown without raw HTML.",
    ),
    (
        "xsrf_disabled",
        _XSRF_OFF,
        "Streamlit cross-site request protection is turned off.\n"
        "Cause: the XSRF server option is disabled, so another site can submit requests as the user.\n"
        "Fix: turn cross-site request protection on.",
    ),
    (
        "cors_disabled",
        _CORS_OFF,
        "Streamlit CORS protection is turned off.\n"
        "Cause: the CORS server option is disabled, so browsers on other origins are accepted.\n"
        "Fix: turn CORS protection on.",
    ),
    (
        "shell_true",
        _SHELL,
        "A command is run through the shell.\n"
        "Cause: the shell interprets metacharacters, so untrusted text can run extra commands.\n"
        "Fix: pass the program and arguments as a list and leave the shell disabled.",
    ),
    (
        "pr_target",
        _PR_TARGET,
        "This workflow checks out pull requests with the base repository's privileges.\n"
        "Cause: the pull request target event runs untrusted code with repository credentials.\n"
        "Fix: trigger on pull_request, and do not check out the pull request head with a token that can write.",
    ),
    (
        "write_all_permissions",
        _WRITE_ALL,
        "The workflow token is granted every permission.\n"
        "Cause: a write-all token lets a compromised workflow change the repository and its packages.\n"
        "Fix: set only the permissions the job uses, such as contents: read.",
    ),
    (
        "contents_write",
        _CONTENTS_WRITE,
        "The workflow token can write repository contents.\n"
        "Cause: write access to contents is broader than a read-only audit job needs.\n"
        "Fix: grant read access unless this job truly has to push commits.",
    ),
]

UNPINNED_ACTION = re.compile(
    r"(?m)^[ \t]*(?:-\s*)?uses:\s*(\S+?)(?:@(\S+))?\s*(?:#.*)?$"
)
PINNED_SHA = re.compile(r"^[0-9a-f]{40}$")
REQUIREMENT_PIN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*==[0-9][A-Za-z0-9.*+!]*$")
FNR_DIGITS = re.compile(r"(?<!\d)(\d{11})(?!\d)")
WORKFLOW_MARK = "/.github/workflows/"


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    kind: str
    message: str
    commit: str | None = None

    def render(self) -> str:
        where = f"{self.path}:{self.line}"
        if self.commit:
            where += f" (commit {self.commit[:12]})"
        return f"{where}: {self.kind}\n{self.message}"


def _secret_message(kind: str) -> str:
    label = kind.replace("_", " ")
    return (
        f"Possible {label}.\n"
        "Cause: a credential is stored in the repository, so anyone who can read the file can use it.\n"
        "Fix: delete it from the file and load it from an environment variable. "
        "Rotate it if it was ever a real credential. "
        "The value is not printed here. History is not rewritten; remove older commits only with the owner's approval."
    )


def _line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def _is_placeholder(value: str) -> bool:
    cleaned = value.strip().strip("'\"").strip().lower()
    if cleaned.startswith("your"):
        return True
    return cleaned in {
        "changeme",
        "placeholder",
        "secret",
        "password",
        "example",
        "todo",
        "xxx",
        "redacted",
        "insert-key",
        "none",
        "null",
        "dummy",
    }


def _looks_like_code(value: str) -> bool:
    return any(character in value for character in "(){}[]<>")


def sensitive_filename(path: str) -> bool:
    name = Path(path).name.lower()
    if name in {".env.example", ".env.sample", ".env.template"}:
        return False
    if name == ".env" or name.startswith(".env."):
        return True
    if name in {"secrets.toml", "credentials.json", "id_rsa", "id_ed25519", "id_dsa"}:
        return True
    return Path(name).suffix in {".pem", ".p12", ".pfx", ".key"}


def _fnr_check_digit(digits: list[int], weights: list[int]) -> int | None:
    total = sum(digit * weight for digit, weight in zip(digits, weights)) % 11
    if total == 1:
        return None
    return 0 if total == 0 else 11 - total


def is_national_id(value: str) -> bool:
    if len(value) != 11 or not value.isdigit():
        return False
    day = int(value[0:2])
    month = int(value[2:4])
    if day > 40:
        day -= 40
    if month > 40:
        month -= 40
    if not (1 <= day <= 31 and 1 <= month <= 12):
        return False
    digits = [int(character) for character in value]
    first = _fnr_check_digit(digits[:9], [3, 7, 6, 1, 8, 9, 4, 5, 2])
    if first is None or first != digits[9]:
        return False
    second = _fnr_check_digit(digits[:10], [5, 4, 3, 2, 7, 6, 5, 4, 3, 2])
    return second is not None and second == digits[10]


def scan_text(path: str, text: str, *, code: bool, requirements: bool) -> list[Finding]:
    findings: list[Finding] = []
    secret_lines: set[int] = set()

    if sensitive_filename(path):
        findings.append(
            Finding(
                path,
                1,
                "sensitive_file",
                "This filename is for secrets or private keys.\n"
                "Cause: the file is tracked, so its contents are part of the repository.\n"
                "Fix: stop tracking it, keep the real file gitignored, and commit only a placeholder such as .env.example.",
            )
        )

    for kind, pattern in TOKEN_PATTERNS:
        for match in pattern.finditer(text):
            line = _line_of(text, match.start())
            secret_lines.add(line)
            findings.append(Finding(path, line, kind, _secret_message(kind)))

    for pattern in (ENV_ASSIGNMENT, QUOTED_ASSIGNMENT):
        for match in pattern.finditer(text):
            value = match.group(match.lastindex or 1)
            if _is_placeholder(value) or _looks_like_code(value) or len(value.strip().strip("'\"")) < 12:
                continue
            line = _line_of(text, match.start())
            if line in secret_lines:
                continue
            secret_lines.add(line)
            findings.append(Finding(path, line, "assigned_secret", _secret_message("assigned secret")))

    for match in FNR_DIGITS.finditer(text):
        if not is_national_id(match.group(1)):
            continue
        findings.append(
            Finding(
                path,
                _line_of(text, match.start()),
                "national_id",
                "Possible national identity number.\n"
                "Cause: an identity number in the repository exposes a person.\n"
                "Fix: remove the number. Do not replace it with another real number. The value is not printed here.",
            )
        )

    if code:
        for kind, pattern, message in UNSAFE_CALLS:
            for match in pattern.finditer(text):
                findings.append(Finding(path, _line_of(text, match.start()), kind, message))
        normalized = path.replace("\\", "/")
        if WORKFLOW_MARK in f"/{normalized}":
            if not re.search(r"(?m)^permissions\s*:", text):
                findings.append(
                    Finding(
                        path,
                        1,
                        "missing_permissions",
                        "This workflow does not set token permissions.\n"
                        "Cause: without a permissions block, the token keeps the repository default, which may be able to write.\n"
                        "Fix: set the smallest permissions the job uses, for example contents: read.",
                    )
                )
            for match in UNPINNED_ACTION.finditer(text):
                action = match.group(1)
                ref = match.group(2)
                if ref and PINNED_SHA.fullmatch(ref):
                    continue
                findings.append(
                    Finding(
                        path,
                        _line_of(text, match.start()),
                        "unpinned_action",
                        f"GitHub Action {action} is not pinned to a commit SHA.\n"
                        "Cause: a tag or branch can be moved, so a later run can execute different code.\n"
                        "Fix: pin uses: to the full 40-character commit SHA of the action.",
                    )
                )

    if requirements and Path(path).name.startswith("requirements") and Path(path).suffix == ".txt":
        for line_number, raw_line in enumerate(text.splitlines(), start=1):
            line = raw_line.strip()
            if not line or line.startswith("#") or line.startswith("-r ") or line.startswith("--"):
                continue
            if REQUIREMENT_PIN.fullmatch(line):
                continue
            findings.append(
                Finding(
                    path,
                    line_number,
                    "unpinned_dependency",
                    f"Dependency '{line.split()[0]}' is not pinned.\n"
                    "Cause: an unpinned install can resolve to a release with a known vulnerability.\n"
                    "Fix: pin it with package==version to a release that passes pip-audit.",
                )
            )
    return findings


def _git(root: Path, args: list[str]) -> bytes:
    result = subprocess.run(["git", *args], cwd=root, capture_output=True)
    if result.returncode != 0:
        raise SystemExit(
            "security_check: git "
            + args[0]
            + " failed, so history could not be scanned. Fix the git repository and run this check again."
        )
    return result.stdout


def _worktree_files(root: Path) -> list[str]:
    git_dir = root / ".git"
    if git_dir.exists():
        raw = _git(root, ["ls-files", "-z", "--cached", "--others", "--exclude-standard"])
        return [name for name in raw.decode("utf-8", "replace").split("\0") if name]
    files: list[str] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if ".git" in path.parts:
            continue
        files.append(path.relative_to(root).as_posix())
    return files


_TOO_LARGE = (
    "This file is too large for the secret scan.\n"
    "Cause: a credential past the size limit would be missed.\n"
    "Fix: remove secrets from the file, or split it so the text can be scanned."
)


def _read_worktree(root: Path, relative: str) -> str | None:
    path = root / relative
    if not path.is_file():
        return None
    if path.suffix.lower() in IMAGE_SUFFIXES:
        return None
    data = path.read_bytes()
    if len(data) > MAX_BYTES:
        return None
    if b"\0" in data[:1024]:
        return None
    return data.decode("utf-8", "replace")


def _history_findings(root: Path) -> list[Finding]:
    if not (root / ".git").exists():
        return []
    commits = _git(root, ["rev-list", "HEAD"]).decode().split()
    findings: list[Finding] = []
    seen: set[tuple[str, str, int, str]] = set()
    for commit in commits:
        listing = _git(root, ["ls-tree", "-r", commit]).decode("utf-8", "replace")
        for line in listing.splitlines():
            # mode type sha<TAB>path
            meta, _, path = line.partition("\t")
            if not path:
                continue
            parts = meta.split()
            if len(parts) < 3 or parts[1] != "blob":
                continue
            sha = parts[2]
            if sensitive_filename(path):
                findings.append(
                    Finding(
                        path,
                        1,
                        "sensitive_file",
                        "This filename is for secrets or private keys.\n"
                        "Cause: the file is in an older commit, so it is still in git history.\n"
                        "Fix: rotate anything that was in it. Rewrite history only with the owner's approval.",
                        commit=commit,
                    )
                )
            if Path(path).suffix.lower() in IMAGE_SUFFIXES:
                continue
            size = int(_git(root, ["cat-file", "-s", sha]).decode().strip() or "0")
            if size > MAX_BYTES:
                findings.append(Finding(path, 1, "unscanned_file", _TOO_LARGE, commit=commit))
                continue
            blob = _git(root, ["cat-file", "-p", sha])
            if b"\0" in blob[:1024]:
                continue
            text = blob.decode("utf-8", "replace")
            for finding in scan_text(path, text, code=False, requirements=False):
                if finding.kind == "sensitive_file":
                    continue
                stamped = Finding(finding.path, finding.line, finding.kind, finding.message, commit=commit)
                key = (commit, stamped.path, stamped.line, stamped.kind)
                if key in seen:
                    continue
                seen.add(key)
                findings.append(stamped)
    log = _git(root, ["log", "--format=%H%x1e%B%x1e", "HEAD"]).decode("utf-8", "replace")
    parts = log.split("\x1e")
    for commit, body in zip(parts[0::2], parts[1::2]):
        if not commit or not body.strip():
            continue
        for finding in scan_text("commit message", body, code=False, requirements=False):
            if finding.kind == "sensitive_file":
                continue
            stamped = Finding(finding.path, finding.line, finding.kind, finding.message, commit=commit)
            key = (commit, stamped.path, stamped.line, stamped.kind)
            if key in seen:
                continue
            seen.add(key)
            findings.append(stamped)
    return findings


def scan_repository(root: Path) -> list[Finding]:
    findings: list[Finding] = []
    for relative in _worktree_files(root):
        path = root / relative
        if (
            path.is_file()
            and path.suffix.lower() not in IMAGE_SUFFIXES
            and path.stat().st_size > MAX_BYTES
        ):
            findings.append(Finding(relative, 1, "unscanned_file", _TOO_LARGE))
            continue
        text = _read_worktree(root, relative)
        if text is None:
            if sensitive_filename(relative):
                findings.append(
                    Finding(
                        relative,
                        1,
                        "sensitive_file",
                        "This filename is for secrets or private keys.\n"
                        "Cause: the file is in the worktree.\n"
                        "Fix: stop tracking it and keep the real file gitignored.",
                    )
                )
            continue
        findings.extend(scan_text(relative, text, code=True, requirements=True))
    if (root / ".git").exists():
        head = _git(root, ["rev-parse", "HEAD"]).decode().strip()
        current = {(item.path, item.line, item.kind) for item in findings}
        for item in _history_findings(root):
            if item.commit == head and (item.path, item.line, item.kind) in current:
                continue
            findings.append(item)
    return findings


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    findings = scan_repository(root)
    if not findings:
        print("security_check: no findings in the current tree or this branch history.")
        return 0
    print(f"security_check: {len(findings)} finding(s).")
    for finding in findings:
        print()
        print(finding.render())
    return 1


if __name__ == "__main__":
    sys.exit(main())

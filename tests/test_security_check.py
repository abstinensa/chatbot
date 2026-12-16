import subprocess
from pathlib import Path

from scripts.security_check import is_national_id, scan_repository, scan_text

ROOT = Path(__file__).resolve().parents[1]


def test_repository_has_no_findings():
    findings = scan_repository(ROOT)
    assert findings == []


def test_api_key_is_reported_without_the_value(tmp_path: Path):
    secret = "sk-" + ("a" * 24)
    (tmp_path / "config.txt").write_text(f'token = "{secret}"\n', encoding="utf-8")
    findings = scan_repository(tmp_path)
    assert any(item.kind == "api_key" for item in findings)
    rendered = "\n".join(item.render() for item in findings)
    assert secret not in rendered


def test_html_and_xsrf_patterns():
    html = "node." + "inner" + "HTML = name"
    html_findings = scan_text("page.html", html, code=True, requirements=False)
    assert any(item.kind == "html_sink" for item in html_findings)

    launch = "--server." + "enableXsrfProtection" + " false"
    xsrf_findings = scan_text("devcontainer.json", launch, code=True, requirements=False)
    assert any(item.kind == "xsrf_disabled" for item in xsrf_findings)

    safe = "--server." + "enableXsrfProtection" + " true"
    assert scan_text("devcontainer.json", safe, code=True, requirements=False) == []


def test_unpinned_dependency_and_action():
    dep = scan_text("requirements.txt", "streamlit\n", code=False, requirements=True)
    assert any(item.kind == "unpinned_dependency" for item in dep)
    pinned = scan_text("requirements.txt", "streamlit==1.68.0\n", code=False, requirements=True)
    assert pinned == []

    workflow = "\n".join(
        [
            "name: t",
            "permissions:",
            "  contents: read",
            "jobs:",
            "  t:",
            "    steps:",
            "      - " + "uses: actions/checkout@v4",
        ]
    )
    action = scan_text(".github/workflows/demo.yml", workflow, code=True, requirements=False)
    assert any(item.kind == "unpinned_action" for item in action)


def test_national_id_and_safe_filename():
    number = _test_national_id()
    assert is_national_id(number)
    broken = number[:-1] + str((int(number[-1]) + 1) % 10)
    findings = scan_text("notes.txt", number + "\n" + broken + "\n", code=False, requirements=False)
    assert [item.kind for item in findings] == ["national_id"]
    assert number not in findings[0].render()
    example = "OPENAI_API_KEY=\nAPP_PASSWORD=\n"
    assert scan_text(".env.example", example, code=True, requirements=False) == []


def test_secret_removed_later_is_still_in_history(tmp_path: Path):
    secret = "sk-" + ("b" * 28)
    subprocess.run(["git", "init"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True)
    (tmp_path / "config.txt").write_text(secret + "\n", encoding="utf-8")
    subprocess.run(["git", "add", "config.txt"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "add secret"], cwd=tmp_path, check=True)
    (tmp_path / "config.txt").write_text("ok\n", encoding="utf-8")
    subprocess.run(["git", "add", "config.txt"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "remove secret"], cwd=tmp_path, check=True)
    findings = scan_repository(tmp_path)
    assert any(item.kind == "api_key" and item.commit for item in findings)
    assert secret not in "\n".join(item.render() for item in findings)


def _test_national_id() -> str:
    weights_first = [3, 7, 6, 1, 8, 9, 4, 5, 2]
    weights_second = [5, 4, 3, 2, 7, 6, 5, 4, 3, 2]
    for serial in range(1000):
        stem = "010100" + f"{serial:03d}"
        digits = [int(character) for character in stem]
        first_mod = sum(digit * weight for digit, weight in zip(digits, weights_first)) % 11
        if first_mod == 1:
            continue
        first = 0 if first_mod == 0 else 11 - first_mod
        with_first = digits + [first]
        second_mod = sum(digit * weight for digit, weight in zip(with_first, weights_second)) % 11
        if second_mod == 1:
            continue
        second = 0 if second_mod == 0 else 11 - second_mod
        return stem + str(first) + str(second)
    raise AssertionError("could not build a checksum fixture")

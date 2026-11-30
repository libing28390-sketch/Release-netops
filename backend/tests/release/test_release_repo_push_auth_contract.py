import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import yaml


ROOT = Path(__file__).resolve().parents[3]
RELEASE_REPOSITORY = "libing28390-sketch/Release-netops"


def _repository_path_from_remote(remote_url: str) -> str:
    """Return a public GitHub owner/repo path without exposing URL credentials."""
    value = remote_url.strip()
    try:
        if "://" in value:
            parsed = urlsplit(value)
            host = parsed.hostname or ""
            path = parsed.path
        else:
            match = re.fullmatch(r"(?:[^@/:]+@)?([^/:]+):(.+)", value)
            if not match:
                return ""
            host, path = match.groups()
    except ValueError:
        return ""

    if host.casefold() != "github.com":
        return ""
    path = path.strip("/")
    if path.casefold().endswith(".git"):
        path = path[:-4]
    parts = path.split("/")
    if len(parts) != 2 or not all(parts):
        return ""
    return "/".join(parts).casefold()


def _is_release_repository_checkout() -> bool:
    # CI's repository identity is authoritative, including for source checkouts
    # that happen to have a release remote configured.
    github_repository = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if github_repository:
        return github_repository.casefold() == RELEASE_REPOSITORY.casefold()

    try:
        remote = subprocess.run(
            ["git", "remote", "get-url", "release"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return False
    if remote.returncode != 0:
        return False
    remote_urls = [line.strip() for line in remote.stdout.splitlines() if line.strip()]
    return (
        len(remote_urls) == 1
        and _repository_path_from_remote(remote_urls[0]) == RELEASE_REPOSITORY.casefold()
    )


def test_release_repository_push_uses_scoped_http_auth_header():
    workflow_path = ROOT / ".github" / "workflows" / "release.yml"
    # The published distribution is the target of the source repository's
    # publishing workflow, not its owner. Never copy publisher credentials
    # or its workflow into the distribution just to satisfy this test.
    if _is_release_repository_checkout():
        assert not workflow_path.exists(), "Publisher workflow must not ship in the release tree"
        return
    workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["release-ubuntu"]["steps"]
    publish_step = next(step for step in steps if step.get("name") == "Commit sanitized Ubuntu release tree")

    assert publish_step["env"]["RELEASE_REPO_TOKEN"] == "${{ secrets.RELEASE_REPO_TOKEN }}"
    script = publish_step["run"]
    assert "https://github.com/libing28390-sketch/Release-netops.git" in script
    assert "${{ secrets.RELEASE_REPO_TOKEN }}@github.com" not in script
    assert "printf 'x-access-token:%s' \"$RELEASE_REPO_TOKEN\"" in script
    assert "::add-mask::$auth_header" in script

    push_commands = [line.strip() for line in script.splitlines() if " push " in line and line.strip().startswith("git -c ")]
    assert len(push_commands) == 2  # main plus an optional version tag
    assert all(line.startswith('git -c "http.https://github.com/.extraheader=') for line in push_commands)

    missing_secret_check = script.index('[[ -z "${RELEASE_REPO_TOKEN:-}" ]]')
    credential_setup = script.index("git remote add origin")
    assert missing_secret_check < credential_setup

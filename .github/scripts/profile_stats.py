"""Refresh the public repository statistics in the profile README."""
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

START = "<!-- PROFILE_STATS:START -->"
END = "<!-- PROFILE_STATS:END -->"


def api_items(path, *, allow_empty=False, **params):
    for page in range(1, 1001):
        query = urlencode(dict(params, per_page=100, page=page))
        request = Request(
            "https://api.github.com" + path + "?" + query,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": "Bearer " + os.environ["GH_TOKEN"],
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        try:
            with urlopen(request, timeout=30) as response:
                items = json.load(response)
        except HTTPError as exc:
            if allow_empty and page == 1 and exc.code == 409:
                return
            raise
        if not isinstance(items, list):
            raise ValueError(f"Expected a list from {path}")
        yield from items
        if len(items) < 100:
            return
    raise RuntimeError(f"Exceeded the pagination limit for {path}")


def measure(owner):
    repos = [
        repo for repo in api_items(f"/users/{owner}/repos", type="owner")
        if not repo["private"] and not repo["fork"]
    ]
    commits = set()
    lines = 0
    # Public clones need no credential; don't pass the workflow token to git or cloc.
    public_env = {key: value for key, value in os.environ.items() if key != "GH_TOKEN"}
    public_env.update(GIT_TERMINAL_PROMPT="0", GIT_LFS_SKIP_SMUDGE="1")
    for repo in repos:
        name = repo["full_name"]
        print(f"Counting {name}", flush=True)
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / "tree"
            subprocess.run(
                ["git", "-c", "core.hooksPath=/dev/null", "clone", "--quiet",
                 "--depth=1", "--no-tags", "--", f"https://github.com/{name}.git", str(tree)],
                check=True, cwd=tmp, env=public_env, timeout=90,
            )
            head = subprocess.run(
                ["git", "rev-parse", "--verify", "HEAD"], cwd=tree,
                capture_output=True, text=True, env=public_env, timeout=15,
            )
            if head.returncode:
                checked = subprocess.check_output(
                    ["git", "for-each-ref", "refs/remotes"], cwd=tree, env=public_env, timeout=15,
                )
                if checked:
                    raise RuntimeError(f"Failed to resolve the default branch for {name}")
                continue  # Empty repository still counts as a repo.
            commits.update(
                commit["sha"] for commit in api_items(
                    f"/repos/{name}/commits", author=owner, sha=head.stdout.strip(), allow_empty=True,
                )
            )
            report = subprocess.check_output(
                ["cloc", "--quiet", "--json", "--vcs=git", "--no-autogen",
                 "--exclude-dir=node_modules,vendor,third_party,third-party,dist,build,target,coverage,generated,.next,.nuxt",
                 r"--not-match-f=(?:[.]min[.]|[.]bundle[.]|[.]generated[.]|[.]lock$|^(?:package-lock|pnpm-lock|npm-shrinkwrap)[.])",
                 "--exclude-lang=Markdown,Text,reStructuredText",
                 "."],
                cwd=tree, env=public_env, timeout=120,
            )
            # cloc produces no report in a tree with no countable source files.
            counts = json.loads(report) if report.strip() else {}
            lines += counts.get("SUM", {}).get("code", 0)
    return len(repos), len(commits), lines


def update_readme(path, stats):
    source = path.read_text(encoding="utf-8")
    pattern = re.escape(START) + r"[\s\S]*?" + re.escape(END)
    values = " | ".join(f"**{value:,}**" for value in stats)
    replacement = (
        f"{START}\n\n"
        "| Public repos | My commits | Lines of code |\n"
        "| :---: | :---: | :---: |\n"
        f"| {values} |\n\n"
        f"{END}"
    )
    updated, count = re.subn(pattern, replacement, source)
    if count != 1:
        raise ValueError("Expected exactly one profile stats block")
    if updated != source:
        path.write_text(updated, encoding="utf-8")


if __name__ == "__main__":
    stats = measure(os.environ["PROFILE_OWNER"])
    print(f"Public repos: {stats[0]:,}; my commits: {stats[1]:,}; lines of code: {stats[2]:,}")
    update_readme(Path("README.md"), stats)

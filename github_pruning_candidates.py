#!/usr/bin/env python3
"""
GitHub Repository Pruning Analyzer

Identifies GitHub repositories that are candidates for deletion or cleanup.

Detects:
    - Forks with inactive upstreams (no commits in specified period)
    - Forks of archived upstream repositories
    - Repositories with paused/disabled Dependabot alerts
    - Orphaned forks (parent repository deleted)
    - DMCA-blocked repositories

Installation:
    uv venv && source .venv/bin/activate
    uv pip install -r requirements.txt

Usage:
    export GITHUB_TOKEN="your_personal_access_token"

    ./github_pruning_candidates.py [username]
    ./github_pruning_candidates.py [username] --forks
    ./github_pruning_candidates.py [username] --inactive-threshold 6mo
    ./github_pruning_candidates.py [username] --inactive-threshold 1y
    ./github_pruning_candidates.py [username] --inactive-threshold 90d
    ./github_pruning_candidates.py [username] --include-orgs
    ./github_pruning_candidates.py [username] --output report.md

Required token scopes: repo, read:org (for private repos)
"""

import os
import sys
import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
import json
import requests

try:
    from dotenv import load_dotenv
    from github import Github, GithubException, Auth
    from tabulate import tabulate
except ImportError:
    print("Missing dependencies. Install with:")
    print("  uv pip install -r requirements.txt")
    sys.exit(1)

# Load .env from script directory
_script_dir = Path(__file__).resolve().parent
load_dotenv(_script_dir / ".env")


def parse_duration(duration_str: str) -> timedelta:
    """Parse a duration string into a timedelta.

    Supported formats:
        - "6mo" or "6m" - 6 months (30 days each)
        - "1y" - 1 year (365 days)
        - "90d" - 90 days
        - "2w" - 2 weeks
        - "12" - 12 months (legacy, for backwards compatibility)

    Returns:
        timedelta representing the duration
    """
    duration_str = duration_str.strip().lower()

    # Legacy: plain integer means months
    if duration_str.isdigit():
        return timedelta(days=int(duration_str) * 30)

    import re

    match = re.match(r"^(\d+)\s*(mo|m|y|d|w)$", duration_str)
    if not match:
        raise ValueError(
            f"Invalid duration format: '{duration_str}'. "
            "Use formats like '6mo', '1y', '90d', '2w'"
        )

    value = int(match.group(1))
    unit = match.group(2)

    if unit in ("mo", "m"):
        return timedelta(days=value * 30)
    elif unit == "y":
        return timedelta(days=value * 365)
    elif unit == "d":
        return timedelta(days=value)
    elif unit == "w":
        return timedelta(weeks=value)

    raise ValueError(f"Unknown duration unit: {unit}")


def get_last_commit_date(repo) -> Optional[datetime]:
    """Get the date of the last commit on the default branch."""
    try:
        commits = repo.get_commits()
        # Iterate to get the first commit (more reliable than totalCount)
        for commit in commits:
            return commit.commit.committer.date
    except GithubException:
        pass
    return None


def check_dependabot_status(token: str, repo_full_name: str) -> dict:
    """Check Dependabot alerts status for a repository using REST API."""
    result = {"status": "unknown", "open_alerts": 0, "paused": False}

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    # Try to get Dependabot alerts
    try:
        response = requests.get(
            f"https://api.github.com/repos/{repo_full_name}/dependabot/alerts",
            headers=headers,
            params={"state": "open", "per_page": 100},
            timeout=10,
        )

        if response.status_code == 200:
            alerts = response.json()
            result["status"] = "enabled"
            result["open_alerts"] = len(alerts)
        elif response.status_code == 403:
            # Check if it's because Dependabot is disabled
            error_msg = response.json().get("message", "").lower()
            if "disabled" in error_msg or "not enabled" in error_msg:
                result["status"] = "disabled"
                result["paused"] = True
            else:
                result["status"] = "no_access"
        elif response.status_code == 404:
            result["status"] = "disabled"
            result["paused"] = True
        else:
            result["status"] = f"error_{response.status_code}"

    except requests.RequestException as e:
        result["status"] = f"error: {str(e)[:50]}"

    return result


def analyze_repos(
    username: str,
    token: str,
    inactive_threshold: timedelta,
    forks_only: bool = False,
    include_orgs: bool = False,
) -> list:
    """Analyze repositories for a GitHub user."""
    auth = Auth.Token(token)
    g = Github(auth=auth, per_page=100)

    # Check if we're querying our own repos (authenticated user)
    authenticated_user = g.get_user()
    if authenticated_user.login.lower() == username.lower():
        # Use authenticated user endpoint - gets all repos including private
        user = authenticated_user
    else:
        # Querying another user
        user = g.get_user(username)

    cutoff_date = datetime.now(timezone.utc) - inactive_threshold
    results = []

    repo_type = "forks" if forks_only else "all"
    print(f"\nAnalyzing {'forks' if forks_only else 'all repos'} for: {username}")
    if include_orgs:
        print("Including organization repositories")
    print(f"Inactive threshold: {inactive_threshold.days} days (before {cutoff_date.date()})")
    print("-" * 60)

    # Get user repos
    if forks_only:
        repos = list(user.get_repos(type="forks"))
    else:
        # Get all repos - need to combine different types to ensure we get everything
        # The 'all' type should include public, private, forks, sources, member
        repos = list(user.get_repos(type="all"))

        # Debug: show what we got
        print(f"Retrieved {len(repos)} repos from API")

        # Check if there are any we might be missing by also trying 'owner' type
        owner_repos = list(user.get_repos(type="owner"))
        fork_repos = list(user.get_repos(type="forks"))

        # Merge any missing repos
        repo_names = {r.full_name for r in repos}
        for r in owner_repos + fork_repos:
            if r.full_name not in repo_names:
                repos.append(r)
                repo_names.add(r.full_name)
                print(f"  Added missing repo: {r.full_name}")

        if len(repos) != len(list(user.get_repos(type="all"))):
            print(f"After merge: {len(repos)} repos")

    # Optionally include org repos
    if include_orgs:
        for org in user.get_orgs():
            try:
                org_repos = list(org.get_repos(type=repo_type))
                repos.extend(org_repos)
                print(f"Added {len(org_repos)} repos from org: {org.login}")
            except GithubException as e:
                print(f"Warning: Could not fetch repos from org {org.login}: {e}")

    total = len(repos)

    for i, repo in enumerate(repos, 1):
        # Skip repos not owned by the user (e.g., repos where user is collaborator)
        if repo.owner.login.lower() != username.lower():
            print(f"[{i}/{total}] Skipping: {repo.full_name} (not owned by {username})")
            continue

        # Check fork status - need to be careful as this might require API call
        is_fork = repo.fork

        # Get parent info safely (might fail for DMCA'd repos)
        parent_name = None
        if is_fork:
            try:
                if repo.parent:
                    parent_name = repo.parent.full_name
            except GithubException as e:
                if e.status == 451:
                    parent_name = "[DMCA blocked]"
                else:
                    parent_name = f"[error: {e.status}]"

        # Show full name for forks to disambiguate
        display_name = f"{repo.name} (fork of {parent_name})" if is_fork else repo.name
        print(f"[{i}/{total}] Analyzing: {display_name}...", end=" ", flush=True)

        result = {
            "name": repo.name,
            "full_name": repo.full_name,
            "url": repo.html_url,
            "is_fork": is_fork,
            "parent": parent_name
            if is_fork and parent_name and not parent_name.startswith("[")
            else None,
            "parent_url": None,
            "last_commit": None,
            "upstream_archived": False,
            "upstream_inactive": False,
            "dependabot_paused": False,
            "dependabot_status": "unknown",
            "open_alerts": 0,
            "issues": [],
            "dmca_notice": None,
            "pruning_candidate": False,
        }

        # Get last commit date for the repo itself
        repo_last_commit = get_last_commit_date(repo)
        if repo_last_commit:
            if repo_last_commit.tzinfo is None:
                repo_last_commit = repo_last_commit.replace(tzinfo=timezone.utc)
            result["last_commit"] = repo_last_commit.date().isoformat()

        # Check parent/upstream info (only relevant for forks)
        if is_fork:
            # Check if we already know parent is DMCA blocked
            if parent_name == "[DMCA blocked]":
                result["issues"].append("DMCA_BLOCKED")
            elif parent_name and parent_name.startswith("[error"):
                result["issues"].append("PARENT_ERROR")
            elif parent_name:
                try:
                    parent_repo = repo.parent
                    if parent_repo:
                        result["parent_url"] = parent_repo.html_url
                        result["upstream_archived"] = parent_repo.archived

                        if parent_repo.archived:
                            result["issues"].append("ARCHIVED")

                        # Check if upstream is inactive
                        upstream_last_commit = get_last_commit_date(parent_repo)
                        if upstream_last_commit:
                            if upstream_last_commit.tzinfo is None:
                                upstream_last_commit = upstream_last_commit.replace(
                                    tzinfo=timezone.utc
                                )
                            if upstream_last_commit < cutoff_date:
                                result["upstream_inactive"] = True
                                result["issues"].append("INACTIVE")
                except GithubException as e:
                    if e.status == 404:
                        result["issues"].append("ORPHANED")
                    elif e.status == 451:
                        # DMCA takedown or other legal block
                        result["issues"].append("DMCA_BLOCKED")
                        # Try to extract the DMCA notice URL if available
                        try:
                            block_info = e.data.get("block", {})
                            if block_info.get("html_url"):
                                result["dmca_notice"] = block_info["html_url"]
                        except (AttributeError, TypeError, KeyError):
                            pass
                    else:
                        result["issues"].append(f"ERROR:{e.status}")
            else:
                # No parent found
                result["issues"].append("ORPHANED")

        # Check Dependabot status
        dep_status = check_dependabot_status(token, repo.full_name)
        result["dependabot_status"] = dep_status["status"]
        result["open_alerts"] = dep_status["open_alerts"]
        result["dependabot_paused"] = dep_status["paused"]

        if dep_status["paused"]:
            result["issues"].append("DEPENDABOT_PAUSED")

        # Determine if it's a pruning candidate
        # For forks: inactive upstream, archived, dependabot paused, orphaned, or DMCA blocked
        # For non-forks: only dependabot paused (user can add more criteria as needed)
        if is_fork:
            result["pruning_candidate"] = (
                result["upstream_inactive"]
                or result["upstream_archived"]
                or result["dependabot_paused"]
                or "ORPHANED" in result["issues"]
                or "DMCA_BLOCKED" in result["issues"]
            )
        else:
            # For non-forks, only flag if dependabot is paused
            result["pruning_candidate"] = result["dependabot_paused"]

        results.append(result)

        status = ", ".join(result["issues"]) if result["issues"] else "OK"
        if not is_fork:
            status = f"[own] {status}"
        print(status)

    g.close()
    return results


def generate_report(
    results: list, output_file: str, username: str, forks_only: bool = False
):
    """Generate a Markdown report of the analysis."""

    # Sort results: pruning candidates first, then by name
    results.sort(key=lambda x: (not x["pruning_candidate"], x["name"]))

    pruning_candidates = [r for r in results if r["pruning_candidate"]]
    forks = [r for r in results if r["is_fork"]]
    own_repos = [r for r in results if not r["is_fork"]]

    with open(output_file, "w", encoding="utf-8") as f:
        f.write("# GitHub Pruning Candidates Report\n\n")
        f.write(f"**User:** {username}\n")
        f.write(f"**Generated:** {datetime.now().isoformat()}\n")
        f.write(f"**Mode:** {'Forks only' if forks_only else 'All repositories'}\n")
        f.write(
            f"**Total Repos:** {len(results)} ({len(forks)} forks, {len(own_repos)} own)\n"
        )
        f.write(f"**Pruning Candidates:** {len(pruning_candidates)}\n\n")

        f.write("## Summary\n\n")

        # Count by issue type (only for forks)
        inactive_count = sum(1 for r in results if r["upstream_inactive"])
        archived_count = sum(1 for r in results if r["upstream_archived"])
        dependabot_count = sum(1 for r in results if r["dependabot_paused"])
        orphaned_count = sum(1 for r in results if "ORPHANED" in r["issues"])
        dmca_count = sum(1 for r in results if "DMCA_BLOCKED" in r["issues"])

        f.write(f"- **Inactive upstream:** {inactive_count} repos\n")
        f.write(f"- **Archived upstream:** {archived_count} repos\n")
        f.write(f"- **Dependabot paused/disabled:** {dependabot_count} repos\n")
        f.write(f"- **Orphaned forks (parent deleted):** {orphaned_count} repos\n")
        f.write(f"- **DMCA blocked:** {dmca_count} repos\n\n")

        # Pruning candidates section
        if pruning_candidates:
            f.write("## 🗑️ Pruning Candidates\n\n")
            f.write("These repos match your pruning criteria:\n\n")

            table_data = []
            for r in pruning_candidates:
                repo_type = "fork" if r["is_fork"] else "own"
                parent_info = (
                    f"[{r['parent']}]({r['parent_url']})"
                    if r["parent"]
                    else ("❌ Deleted" if r["is_fork"] else "-")
                )
                table_data.append(
                    [
                        f"[{r['name']}]({r['url']})",
                        repo_type,
                        parent_info,
                        r["last_commit"] or "N/A",
                        ", ".join(r["issues"]),
                    ]
                )

            f.write(
                tabulate(
                    table_data,
                    headers=["Repo", "Type", "Upstream", "Last Commit", "Issues"],
                    tablefmt="github",
                )
            )
            f.write("\n\n")

            # Quick delete commands
            f.write("### Quick Delete Commands\n\n")
            f.write("```bash\n")
            f.write("# Delete these repos (review carefully first!)\n")
            for r in pruning_candidates:
                f.write(f"gh repo delete {r['full_name']} --yes\n")
            f.write("```\n\n")

        # Full details
        f.write("## All Repos Detail\n\n")

        table_data = []
        for r in results:
            status = "🗑️" if r["pruning_candidate"] else "✅"
            repo_type = "fork" if r["is_fork"] else "own"
            parent_info = r["parent"] or ("-" if not r["is_fork"] else "❌ Deleted")
            table_data.append(
                [
                    status,
                    r["name"],
                    repo_type,
                    parent_info,
                    r["last_commit"] or "N/A",
                    r["dependabot_status"],
                    ", ".join(r["issues"]) or "-",
                ]
            )

        f.write(
            tabulate(
                table_data,
                headers=[
                    "",
                    "Repo",
                    "Type",
                    "Upstream",
                    "Last Commit",
                    "Dependabot",
                    "Issues",
                ],
                tablefmt="github",
            )
        )
        f.write("\n\n")

        # Legend
        f.write("## Legend\n\n")
        f.write("- **INACTIVE**: Upstream has no commits in the specified period\n")
        f.write("- **ARCHIVED**: Upstream repository is archived\n")
        f.write("- **DEPENDABOT_PAUSED**: Dependabot alerts are disabled\n")
        f.write("- **ORPHANED**: Parent repository no longer exists\n")
        f.write("- **DMCA_BLOCKED**: Repository blocked due to DMCA takedown\n")

    print(f"\nReport written to: {output_file}")

    # Also output JSON for programmatic use
    json_file = output_file.replace(".md", ".json")
    with open(json_file, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    print(f"JSON data written to: {json_file}")


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="Analyze GitHub repositories for pruning candidates"
    )
    parser.add_argument(
        "username",
        nargs="?",
        default="ksylvan",
        help="GitHub username (default: ksylvan)",
    )
    parser.add_argument(
        "--forks",
        action="store_true",
        help="Only analyze forked repositories (default: analyze all repos)",
    )
    parser.add_argument(
        "--include-orgs",
        action="store_true",
        help="Include repositories from organizations you belong to",
    )
    parser.add_argument(
        "--inactive-threshold",
        type=str,
        default="12mo",
        metavar="DURATION",
        help="Inactivity threshold: e.g., '6mo', '1y', '90d', '2w' (default: 12mo)",
    )
    parser.add_argument(
        "--output",
        default="pruning_candidates.md",
        help="Output file path (default: pruning_candidates.md)",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("GITHUB_TOKEN"),
        help="GitHub token (or set GITHUB_TOKEN env var)",
    )

    args = parser.parse_args()

    if not args.token:
        print("Error: GitHub token required.")
        print("Set GITHUB_TOKEN environment variable or use --token")
        print("\nCreate a token at: https://github.com/settings/tokens")
        print(
            "Required scopes: repo (for private repos), public_repo (for public only)"
        )
        sys.exit(1)

    try:
        inactive_threshold = parse_duration(args.inactive_threshold)
    except ValueError as e:
        print(f"Error: {e}")
        sys.exit(1)

    results = analyze_repos(
        args.username, args.token, inactive_threshold, args.forks, args.include_orgs
    )
    generate_report(results, args.output, args.username, args.forks)

    # Print summary
    pruning = [r for r in results if r["pruning_candidate"]]
    forks = [r for r in results if r["is_fork"]]
    print(f"\n{'=' * 60}")
    print(f"SUMMARY: {len(pruning)} of {len(results)} repos are pruning candidates")
    print(f"         ({len(forks)} forks, {len(results) - len(forks)} own repos)")
    if pruning:
        print("\nPruning candidates:")
        for r in pruning:
            repo_type = "fork" if r["is_fork"] else "own"
            print(f"  - {r['name']} [{repo_type}]: {', '.join(r['issues'])}")


if __name__ == "__main__":
    main()

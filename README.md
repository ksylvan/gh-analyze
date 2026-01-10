# GitHub Repository Pruning Analyzer

A Python utility that identifies GitHub repositories that are candidates for deletion or cleanup, helping you maintain a cleaner GitHub profile.

## Features

- **Inactive Upstream Detection**: Finds forks whose parent repositories haven't been updated in a specified period (default: 12 months)
- **Archived Upstream Detection**: Identifies forks of archived parent repositories
- **Dependabot Status Check**: Flags repositories with paused or disabled security alerts
- **Orphaned Fork Detection**: Discovers forks whose parent repositories have been deleted
- **DMCA-Blocked Detection**: Identifies repositories blocked due to takedown notices

## Installation

```bash
# Clone the repository
git clone https://github.com/ksylvan/gh-analyze.git
cd gh-analyze

# Create virtual environment and install dependencies
uv venv
source .venv/bin/activate
uv pip install -r requirements.txt
```

## Configuration

Set your GitHub Personal Access Token:

```bash
export GITHUB_TOKEN="your_personal_access_token"
```

Or create a `.env` file:

```bash
GITHUB_TOKEN=your_personal_access_token
```

**Required token scopes:**

- `repo` - For accessing private repositories
- `public_repo` - Sufficient for public repos only

## Usage

```bash
# Analyze all repos for a user (defaults to 'ksylvan')
./github_pruning_candidates.py [username]

# Analyze only forked repositories
./github_pruning_candidates.py [username] --forks

# Change inactivity threshold (supports: 6mo, 1y, 90d, 2w)
./github_pruning_candidates.py [username] --inactive-threshold 6mo

# Include organization repositories
./github_pruning_candidates.py [username] --include-orgs

# Specify custom output file
./github_pruning_candidates.py [username] --output my_report.md

# Use explicit token
./github_pruning_candidates.py [username] --token ghp_xxxx
```

## Output

The tool generates two output files:

1. **Markdown report** (`pruning_candidates.md`) - Human-readable summary with:
   - Statistics and counts by issue type
   - Pruning candidates table with quick-delete commands (`gh repo delete`)
   - Full details table for all repositories
   - Legend explaining issue types

2. **JSON report** (`pruning_candidates.json`) - Machine-readable data for programmatic processing

### Issue Type Legend

| Code | Meaning |
|------|---------|
| `I` | Inactive upstream (no commits in threshold period) |
| `A` | Archived upstream |
| `D` | Dependabot paused/disabled |
| `O` | Orphaned fork (parent deleted) |
| `X` | DMCA-blocked repository |

## Requirements

- Python 3.8+
- PyGithub
- requests
- tabulate

## License

MIT License

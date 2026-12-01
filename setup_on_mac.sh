#!/usr/bin/env bash
# One-time setup, run on your Mac: creates github.com/YobieBenjamin/state-foreign-aid-master,
# pushes the code, turns on the GitHub Pages site and starts the first full build.
# Usage:  bash ~/Downloads/setup_on_mac.sh
set -euo pipefail
OWNER=YobieBenjamin; REPO=state-foreign-aid-master
BUNDLE="${1:-$HOME/Downloads/state-foreign-aid-master.bundle}"
[[ -f "$BUNDLE" ]] || { echo "Can't find $BUNDLE — download state-foreign-aid-master.bundle to Downloads first."; exit 1; }

# GitHub CLI: install and sign in if needed (the sign-in opens your browser once)
if ! command -v gh >/dev/null 2>&1; then
  command -v brew >/dev/null 2>&1 || { echo "Homebrew is needed to install the GitHub CLI: https://brew.sh"; exit 1; }
  brew install gh
fi
gh auth status >/dev/null 2>&1 || gh auth login --hostname github.com --git-protocol https --web
gh auth setup-git >/dev/null 2>&1 || true

DIR="$HOME/$REPO"
if [[ ! -d "$DIR/.git" ]]; then
  git clone -q -b main "$BUNDLE" "$DIR"
fi
cd "$DIR"
git remote remove origin 2>/dev/null || true

if ! gh repo view "$OWNER/$REPO" >/dev/null 2>&1; then
  gh repo create "$OWNER/$REPO" --public \
    --description "Open, searchable database of U.S. State Department foreign-aid awards since USAID's 2025 shutdown, linked to USAID project history" \
    --homepage "https://yobiebenjamin.github.io/$REPO/"
fi
git remote add origin "https://github.com/$OWNER/$REPO.git"
git push -u origin main          # this push also starts the first full build (GitHub Actions)

# Serve the site from the main branch (GitHub Pages)
gh api -X POST "repos/$OWNER/$REPO/pages" -f "source[branch]=main" -f "source[path]=/" >/dev/null 2>&1 \
  || gh api -X PUT "repos/$OWNER/$REPO/pages" -f "source[branch]=main" -f "source[path]=/" >/dev/null 2>&1 || true
gh api -X PUT "repos/$OWNER/$REPO/actions/permissions/workflow" -f default_workflow_permissions=write >/dev/null 2>&1 || true

sleep 15
# start the build by hand if the push didn't (e.g. GitHub skipped the path filter on a new repo)
if [[ -z "$(gh run list -R "$OWNER/$REPO" -L 1 --json databaseId -q '.[].databaseId' 2>/dev/null)" ]]; then
  gh workflow run build.yml -R "$OWNER/$REPO" -f publish=true >/dev/null 2>&1 || true
  sleep 5
fi
echo
echo "Repo:   https://github.com/$OWNER/$REPO"
echo "Build:  https://github.com/$OWNER/$REPO/actions  (first full build takes about 30–90 minutes)"
echo "Site:   https://yobiebenjamin.github.io/$REPO/  (shows data once the build publishes)"
gh run list -R "$OWNER/$REPO" -L 1 2>/dev/null || true

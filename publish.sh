#!/usr/bin/env bash
# Publish output/ to GitHub: compact files into results/ (committed, served by GitHub Pages) + full zip as a Release.
set -euo pipefail
cd "$(dirname "$0")"
OUT="${STATE_OUTPUT_DIR:-output}"
[[ -f "$OUT/REPORT.md" ]] || { echo "No $OUT/ yet. Run ./run.sh first."; exit 1; }
grep -q "^PASSED" "$OUT/REPORT.md" || { echo "Validation did not pass; not publishing."; exit 1; }
LOCAL_ONLY="${LOCAL_ONLY:-0}"

TAG="data-$(date -u +%Y-%m-%d-%H%M)"
mkdir -p results && rm -f results/*
cp "$OUT"/REPORT.md "$OUT"/stats.json "$OUT"/state_by_country.csv "$OUT"/health_compacts.csv \
   "$OUT"/funding_opportunities.csv "$OUT"/federal_accounts.csv results/
cp "$OUT"/*.parquet results/
gzip -9 -c "$OUT/state_awards.csv" > results/state_awards.csv.gz
find results -type f -size +95M -print -delete | sed 's/^/over 100 MB, Release only: /'
(cd results && rm -f SHA256SUMS && sha256sum -- * > SHA256SUMS)
[[ "$LOCAL_ONLY" == 1 ]] && { echo "results/ refreshed (local only)"; exit 0; }

ZIP="state_foreign_aid_master_${TAG}.zip"
(cd "$OUT" && zip -q -9 "$OLDPWD/$ZIP" *.csv *.parquet state.duckdb REPORT.md stats.json)
# commit results/ and the regenerated static pages and push them as a fast-forward of main; if another publisher
# (the static-pages workflow) pushed first, the pages are regenerated from the merged state (publish_git.sh)
SNAP="$(mktemp -d)"; cp -a results/. "$SNAP"/
./publish_git.sh "Publish results ${TAG}" "restore_results '$SNAP'; stage_pages"
if command -v gh >/dev/null 2>&1; then
  gh release create "$TAG" "$ZIP" --title "State foreign-aid master database ${TAG}" --notes-file "$OUT/REPORT.md"
  echo "Release ${TAG} published."
fi

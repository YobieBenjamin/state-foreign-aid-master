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
git config user.name >/dev/null || git config user.name "github-actions[bot]"
git config user.email >/dev/null || git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add results
git commit -q -m "Publish results ${TAG}" || echo "results/ unchanged"
git pull -q --rebase origin "$(git rev-parse --abbrev-ref HEAD)" || true
git push -q origin HEAD
if command -v gh >/dev/null 2>&1; then
  gh release create "$TAG" "$ZIP" --title "State foreign-aid master database ${TAG}" --notes-file "$OUT/REPORT.md"
  echo "Release ${TAG} published."
fi

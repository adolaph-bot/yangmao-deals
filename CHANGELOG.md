# Changelog

## 2026-12-21

- Website: `/` now serves a searchable deal feed page (previously JSON only);
  the JSON API moved to `/api/deals` (unchanged payload), plus `/health`.
- Optional model analysis: `POST /api/analyze {"title", "url"}` asks any
  OpenAI-compatible model whether a deal is official credit or virtual
  relay credit, what the eligibility gates are, and whether it is worth
  claiming. Off unless `YANGMAO_LLM_API_KEY` + `YANGMAO_LLM_MODEL` are set;
  unconfigured deployments answer 503 instead of faking an analysis.
- Scoring: relay / 公益站 virtual credits are capped at score 20 so a large
  nominal balance can never enter the high-value alert band.
- Restart fix: the last persisted snapshot is loaded on startup, so the feed
  is not empty while the first refresh runs.
- Tests: `python3 -m unittest discover -s tests` covers scoring, dedup,
  snapshot restore, and the unconfigured-model path.

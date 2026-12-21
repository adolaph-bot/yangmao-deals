# Yangmao Deals （羊毛空间）

A lightweight, dependency-free backend that aggregates free-tier / free-credit /
deal intelligence ("yangmao", literally "wool-pulling" — hunting freebies) from
15 public sources, scores every item by estimated value, deduplicates, and
serves a single JSON API for dashboards and alert bots.

Built and maintained by an independent developer for personal use; running in
production since December 2026 on a small VPS, refreshing every 10 minutes and
feeding a dashboard plus a high-value alert pipeline (score >= 70).

## Features

- **Multi-source aggregation (15 fetchers)** — RSS feeds (LINUX DO welfare
  board, NodeSeek, VPSlu), deal sites (Ping4U), X posts via daily digest,
  V2EX hot topics, OpenRouter's model catalog (new zero-price models),
  GitHub datasets and commit Atom feeds of community freebie trackers.
- **Value scoring** — keyword boosts (free credit, API, VPS, Claude/GPT/Gemini,
  membership, $ amounts), dollar-amount bonus capped at 100, blocklist for
  noise (game giveaways, raffles, coupons). Grades: `必薅` (>=60),
  `值得` (>=30), `可看` (<30).
- **Deduplication** — by canonical URL, highest score wins; top 80 kept.
- **Timestamp honesty** — publish times come from the source, never from fetch
  time: RSS `pubDate`, X snowflake IDs decoded from post URLs, GitHub Atom
  `updated`, OpenRouter model `created`, dataset `verified_at`. Items without
  a trustworthy time carry `published: null` instead of a fabricated one.
- **Resilience** — each fetcher fails independently; per-source counts/errors
  are reported in the API payload. State is persisted with an atomic
  write-then-rename so readers never see truncated JSON.
- **Zero dependencies** — Python 3 standard library only (plus `curl`).

## Quick start

```bash
git clone https://github.com/adolaph-bot/yangmao-deals.git
cd yangmao-deals
python3 yangmao_backend.py
# Website:  http://127.0.0.1:18790/          (searchable deal feed)
# JSON API: http://127.0.0.1:18790/api/deals
# Health:   http://127.0.0.1:18790/health
```

Configuration via environment variables (see `.env.example`):

| Variable | Default | Meaning |
|---|---|---|
| `YANGMAO_PORT` | `18790` | HTTP listen port |
| `YANGMAO_DATA` | `./data.json` | State snapshot path |
| `YANGMAO_REFRESH` | `600` | Refresh interval, seconds |
| `YANGMAO_LLM_API_KEY` | _(unset)_ | Optional: enables model analysis |
| `YANGMAO_LLM_BASE_URL` | `https://api.openai.com/v1` | Any OpenAI-compatible endpoint |
| `YANGMAO_LLM_MODEL` | _(unset)_ | Model name for analysis |

## API

`GET /api/deals` returns:

```json
{
  "updated": 1797784793,
  "sources": {"Ping4U": 15, "X": 15, "OpenRouter": 4},
  "items": [
    {"title": "...", "url": "https://...", "source": "Ping4U",
     "published": "Mon, 21 Dec 2026 02:18:00 +0800",
     "score": 120, "grade": "必薅"}
  ]
}
```

## Website

`/` serves a dependency-free feed page: ranked cards with score, grade,
source and publish time, plus title/source search. It renders `/api/deals`
with `textContent` only, so scraped titles cannot inject markup.

## Model analysis (optional)

With `YANGMAO_LLM_API_KEY` and `YANGMAO_LLM_MODEL` set (any OpenAI-compatible
endpoint, e.g. a local gateway), `POST /api/analyze` with
`{"title": "...", "url": "..."}` asks the model whether the deal is official
credit or virtual relay credit, what the eligibility gates are (region /
card / student / new user), and whether it is worth claiming. Without a key
it answers `503` — it never fabricates an analysis, and the aggregator itself
spends nothing.

Relay / 公益站 virtual credits are capped at score 20 in `score()`: a large
nominal balance there is not spendable official credit and must never enter
the high-value alert band.

## Tests

```bash
python3 -m unittest discover -s tests
```

## How scoring works

See `score()` in `yangmao_backend.py`: +10 per value keyword, +dollar amount
(capped), blocklist returns -1 (dropped). Source-specific floors apply
(e.g. X digest items need score >= 20, NodeSeek >= 10).

## Roadmap

- More sources (Telegram channels, additional RSS)
- Eligibility extraction (region / card / student / expiry) per item
- Webhook alerts for score >= 70 items
- Per-item model analysis cached alongside the feed

## License

MIT — see [LICENSE](LICENSE).

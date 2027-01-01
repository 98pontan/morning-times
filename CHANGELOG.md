# Changelog

All notable changes to the backend. Versions follow [semantic versioning](https://semver.org).

## [Unreleased]

### Added
- Report previews (0.2.4): each stock chooses what comes before its quarterly report with
  `settings.report_alert`: `notice` (the short alert, default), `analysis` or `none`. `analysis` is an
  AI-written email `earnings_notice_days` ahead, at `scheduler.report_time` (default 07:00), covering the
  market's expectations for the quarter, analyst consensus, price targets and rating changes, the outlook
  and recent news, with the key numbers from Yahoo Finance above the AI text. Without AI the numbers are
  sent as plain sentences. `POST /api/watch-items/{id}/report-preview` sends one now.
- New source kind `yahoo`: Yahoo Finance news per watched stock. The URL is a template with `{symbol}`,
  fetched once per stock in the section; the articles are tagged with that stock even when they do not
  name it (0.2.4).
- `pytest --network tests/test_feeds.py` checks that every feed the app ships with (seed.yaml, the SVT
  regional editions, Yahoo Finance per stock) answers with recent articles. Skipped without `--network` (0.2.4).
- EFN and Yahoo Finance in the economy section: seed.yaml, and migration 0006 adds them to existing
  databases (0.2.4).
- Price-move alerts list the stock's news from the last 36 hours, best rated first (0.2.4).
- `GET /api/articles` and `GET /api/lead` take `symbol`: only news about that watched stock (0.2.4).
- Lead story per section (`GET /api/lead`, same filters as `/api/articles`): the biggest story in the
  time window, picked from the AI importance rating plus how many other sources run it, a nudge for
  the reader's watches and for having a picture. Returns the same story from other sources too.
- Article pictures: from the feed (media:content/thumbnail, image enclosures, `<img>`), and for a lead
  story the page's larger `og:image` and longer description, read once (migration 0005).
  `ArticleOut` has `image_url`.

### Fixed
- Aftonbladet's feed moved (the old URL gives 404): migration 0007 switches it to
  `rss.aftonbladet.se/rss2/small/pages/sections/senastenytt/` (0.2.4).
- Feed items older than 7 days are skipped; EFN lists months of articles (0.2.4).
- A price move was alerted again on weekends and holidays (Friday's move on Saturday and Sunday):
  moves are now keyed on the trading day, and US stocks are alerted once per session (0.2.4).

### Changed
- The alert job rates articles before checking prices, so a move alert shows rated news (0.2.4).
- The AI now rates every new article, not only those about watched items. Unwatched articles get a
  general news value for their section, used to pick the lead; alerts still come only from watches.
  Watched articles are rated first, so alerts are not delayed.

## [0.1.0] - unreleased

First versioned release.

### Added
- Login with Keycloak (OIDC). Visitors can read; changes need a member of the `newspaper` group.
- Personal watches: each user follows their own stocks, teams, regions, places and warning areas,
  starting from a copy of the defaults. Alerts are emailed to the owner (migration 0004).
- `GET /api/auth` (login settings for the UI), `GET /api/me`, version in `/healthz`.
- Weather map of Sweden per county with a time slider (`GET /api/weather/map`).
- Energy section "El": spot prices per zone, live production and flows, nuclear status and a
  weekly price outlook written by AI once per day (migration 0003).
- AI fallback chain: Gemini, then OpenRouter (free models), Mistral or a local Ollama when configured.
  Gemini retries short network and "high demand" errors.

### Changed
- CI tags images with the branch name, the short commit and, for `v*` tags, the version.
  `latest` only follows main.
- Rule-based outlook headline names the days that stand out; reactor returns are sorted by date.

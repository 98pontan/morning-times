# Changelog

All notable changes to the backend. Versions follow [semantic versioning](https://semver.org).

## [Unreleased]

### Added
- Lead story per section (`GET /api/lead`, same filters as `/api/articles`): the biggest story in the
  time window, picked from the AI importance rating plus how many other sources run it, a nudge for
  the reader's watches and for having a picture. Returns the same story from other sources too.
- Article pictures: from the feed (media:content/thumbnail, image enclosures, `<img>`), and for a lead
  story the page's larger `og:image` and longer description, read once (migration 0005).
  `ArticleOut` has `image_url`.

### Changed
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

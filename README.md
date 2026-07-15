# camoufox-crash-fix

A minimal fork of the [`camoufox`](https://github.com/daijro/camoufox) **launcher**
(pip package, pinned at upstream `0.4.11`) that resolves its browser binary to a
**self-built Firefox 150 build carrying the juggler uncaught-error fix
([daijro/camoufox#625](https://github.com/daijro/camoufox/pull/625))**, published
as a GitHub release asset on this **public** repo.

## Why this exists

On some sites Firefox's juggler emits `Page.uncaughtError` with no `location`;
Playwright's driver reads `pageError.location.url` unconditionally and the Node
driver dies, hanging the Python side. Upstream merged the browser-side fix
(#625) into `main` on 2026-06-04, **but ships no usable Linux x86_64 binary with
it**: the newest *complete* build (`v150.0.2`, `alpha.26`) predates the merge,
and `v152.0.2-alpha` ships a broken artifact with no Firefox binary at all. The
pip launcher is also frozen at `0.4.11`.

The fix is 13 lines of JavaScript, and the juggler ships as plain JS inside
`omni.ja` (not compiled into `libxul`). So we don't rebuild Firefox - we patch
`omni.ja` on top of the complete upstream v150 build.

## Where `camoufox/` comes from

The `camoufox/` directory is the upstream **camoufox `0.4.11` pip package,
vendored verbatim** - snapshotted from an installed copy
(`.venv/lib/python3.12/site-packages/camoufox/`), excluding `__pycache__/` and
`GeoLite2-City.mmdb` (the ~63 MB GeoLite DB is not source; `camoufox.locale`
downloads it on demand). It is a snapshot, not a git subtree of upstream, so it
carries no upstream history - fine because we pin upstream at `0.4.11` (frozen
since Jan 2025). Every file is unmodified upstream **except** `camoufox/pkgman.py`
(the fork edits - search `FORK_`). To move to a newer upstream,
re-vendor from that version and re-apply the `pkgman.py` edits.

## How it works

Two artifacts, one repo:

1. **`build_camoufox_fork.py`** - takes the complete upstream v150 x86_64
   zip, applies #625 to `chrome/juggler/content/{content/Runtime.js,
   content/PageAgent.js,protocol/Protocol.js}`, repackages `omni.ja`, bumps the
   BuildID (startup-cache invalidation) and produces
   `camoufox-150.0.2-fix.1-lin.x86_64.zip`. It aborts loudly if upstream's
   juggler drifts from the expected pre-image.
2. **`camoufox/pkgman.py`** - edits vs upstream (search `FORK_`):
   - `fetch_latest()` targets the pinned **GitHub release asset** directly
     (`https://github.com/<FORK_REPO>/releases/download/v<label>/<asset>`), no
     releases-API query, no version-sort games;
   - `camoufox_path()` reuses the on-disk cache **only if its label equals
     `FORK_EXPECTED`** - any other binary (empty cache, or a stale one) is wiped
     and re-fetched automatically.

`.github/workflows/release.yml` builds the binary on a `v*-fix.*` tag and
attaches it to the GitHub release, so the download URL `pkgman` builds resolves
to this repo's own release asset.

## No token needed (public repo)

The repo is public, so release assets are **anonymously downloadable** - the
launcher fetches with a plain HTTPS `GET`, no credentials. (If the repo were ever
made private, downloads would need a token; it is not, so there is nothing to
provision.)

## Consuming it

Pin the fork in `pyproject.toml` - nothing else changes (`import camoufox…`
and the `camoufox[geoip]` extra keep working):

```toml
[tool.uv.sources]
camoufox = { git = "https://github.com/zupanibla/camoufox-crash-fix.git", tag = "v150.0.2-fix.1" }
```

Then `uv sync`. On the first `Camoufox(...)` launch the launcher provisions the
pinned binary into `~/.cache/camoufox` (a one-time ~650 MB download; the cache
persists). No install scripts, no `camoufox fetch`, no launcher patching at
deploy time. A stale cache from a previous build is replaced automatically. The
GeoLite2 DB is downloaded on first geoip use by `camoufox.locale`, so it is
intentionally not shipped in the wheel.

## Cutting a new binary

1. If needed, point `UPSTREAM_ZIP_URL` (in `.github/workflows/release.yml`) at a
   newer *complete* upstream build.
2. Bump `FORK_VERSION`/`FORK_RELEASE` in `camoufox/pkgman.py` and `version` in
   `pyproject.toml`.
3. Tag `v<FORK_VERSION>-<FORK_RELEASE>` (e.g. `v150.0.2-fix.2`) and push. CI
   builds the binary and attaches it to the release.
4. Bump the `tag` in the consumer's `[tool.uv.sources]` and `uv sync`.

## Scope / caveats

- **Linux x86_64 only.** Add other targets by extending the CI matrix and
  publishing their assets; `pkgman` builds the asset name from the current arch.
- Provisioning is lazy (first launch). Fine where the cache persists (dev, the
  browser regression test, a mounted volume). For ephemeral prod containers,
  bake the binary at image-build time instead.
- Keep `build_camoufox_fork.py`'s pre-image in sync with upstream's
  juggler; it fails fast if a future base build changes those lines.

## License

MIT, from upstream camoufox (© daijro). This fork adds the `omni.ja` build tool
and the `pkgman` binary-resolution changes described above. See `LICENSE`.

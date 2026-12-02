# Maintenance

## How it works

`scripts/build_profile.py` (Python standard library only) reads `config/profile.json` and the
public GitHub API, then:

- writes the SVG cards under `assets/` (each in a `-dark` and a `-light` version),
- fills the blocks between `<!-- PROFILE:NAME:START -->` and `<!-- PROFILE:NAME:END -->` in
  `README.md`. Text outside those markers is hand-written and never touched.

`.github/workflows/update-profile.yml` runs it daily (02:17 UTC), on manual dispatch, and on any
push that changes `config/**` or `scripts/**`. It commits only when something changed, with the
message `chore(bot): refresh profile data from GitHub API`. It uses the built-in `GITHUB_TOKEN`
and actions pinned to commit SHAs.

## Common edits

| I want to... | Edit |
|---|---|
| Change a project's phase or status | `config/profile.json` → `building[].phase` or `projects[].status` |
| Feature a different repo | `config/profile.json` → `projects` |
| Add a learning topic | `config/profile.json` → `learning` (the line shows only when the list is not empty) |
| Add an article | `config/profile.json` → `articles` as `{"title", "url", "date"}` (https links only) |
| Hide a repo from activity lists | `config/profile.json` → `hide_repos` |
| Change the about text or "How I work" | `README.md` directly (outside the markers) |

Push the change, and the workflow rebuilds everything. To run it locally:

```powershell
$env:GH_TOKEN = gh auth token; python -I scripts/build_profile.py
```

## Metric definitions

| Metric | Definition |
|---|---|
| Public repos | `public_repos` from `/users/{user}`; it includes this profile repo |
| Stars on my repos | Sum of stargazers on my own public, non-fork repos (not repos I starred) |
| Followers | `followers` from `/users/{user}` |
| Contributions, last 12 months | `contributionCalendar.totalContributions` from GraphQL (needs a token; otherwise the last known value is kept) |
| Languages | Bytes per language from `/repos/{repo}/languages` across my public non-fork repos (minus this one) plus `language_extra_repos`; languages under 0.1% are dropped |
| Last public push | Newest `pushed_at` among my visible repos in `activity_owners`, labelled "last push" (not a commit date) |
| Recent public activity | `/users/{user}/events/public`, only repos owned by `activity_owners`, no forks, no bots, no profile repo, no `hide_repos`; one entry per repo per day, max 5. Push events no longer include commit counts, so none are shown |
| Latest releases | Published releases on my repos and featured repos; the section is hidden when there are none |

## Safety

- Every API call happens before anything is written. On any API error the script keeps all files
  and exits 0.
- Every SVG is parsed as XML before writing, and rejected if it has a script or an `http://` load.
- Files are written atomically, and only when their content changes.
- `assets/analytics/state.json` holds a hash of the generated output and the "last changed" date.
  The date moves only when the data changes, so running the script twice changes nothing.
- All API text is escaped for SVG and Markdown. Only `https://` links are written.

## Known quirks

- GitHub caches the profile README for a few minutes after a push.
- LinkedIn returns HTTP 999 to scripts; that is normal.
- SVGs shown through `<img>` cannot load external files, so logos are embedded as base64.

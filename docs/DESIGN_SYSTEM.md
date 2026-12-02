# Design system

## Colour tokens

| Token | Dark | Light |
|---|---|---|
| Background | `#0D1117` | `#FFFFFF` |
| Card | `#161B22` | `#F6F8FA` |
| Elevated | `#21262D` | `#EAEEF2` |
| Border | `#30363D` | `#D0D7DE` |
| Text | `#F0F6FC` | `#1F2328` |
| Muted | `#8B949E` | `#59636E` |
| Accent | `#58A6FF` | `#0969DA` |

Tokens live in `THEMES` in `scripts/build_profile.py`. Every card is built twice and chosen with
`<picture>` + `prefers-color-scheme`.

## Type

- Sans: `Inter, 'Segoe UI', -apple-system, BlinkMacSystemFont, Helvetica, Arial, sans-serif`
- Mono: `'JetBrains Mono', Consolas, 'SFMono-Regular', Menlo, monospace`
- Card titles 17 px, body 14.5 px, labels 11–13 px (nothing below 10.5 px at desktop size).

## Layout

The README column on a desktop profile is 831 px wide.

- Two cards per row: `width="410"` (focus, stack, projects)
- Full-width cards: `width="100%"` (banner, status, analytics)
- Contact buttons: `width="160"`

Cards in the same group share one height, so rows line up.

## Icons

- Section and card icons: Lucide (`assets/icons/lucide-src`, ISC licence), inlined into cards
  or baked into coloured copies under `assets/icons/lucide/` (`currentColor` turns black in `<img>`).
- Technology logos: Devicon (`assets/icons/tech-src`, MIT), plus Expo from Simple Icons (CC0),
  embedded as base64 data URIs. Black logos (GitHub, Expo) are recoloured for dark mode.
- No emojis, no animations, no external image services.

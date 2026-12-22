# Botler Brand Guidelines & Assets

This directory holds Markdown brand documentation and high-resolution master source assets for **Botler**. Keeping docs and raw masters under `docs/brand/` keeps the Docker runtime image lean while colocating brand standards alongside the application source.

---

## Directory Structure

### 1. Brand Documentation (`stacks/botler/docs/brand/`)

- [`style_guide.md`](./style_guide.md) — Official visual identity, multi-theme CSS token system, 3D vs. Material icon policy, typography, and voice/tone guidelines.
- `source-assets/` — Untouched high-resolution master JPEGs and GIFs (excluded from Docker builds):
  - `source-assets/icons/icon.jpeg` (2048×2048 master Bowtie Hex Emblem)
  - `source-assets/ui/header.jpeg`, `image_1.jpeg`, `image_2.jpeg` (master 3D renders)
  - `source-assets/animated/animated_icon.gif`, `animated_logo_1.gif`, `animated_logo_2.gif` (master animations)

### 2. Optimized Runtime Site Images (`stacks/botler/src/botler/static/images/`)

FastAPI mounts `src/botler/static/` at `/static` (see [`src/botler/app.py`](../../src/botler/app.py)). Only lightweight, web-ready assets live here:

| Directory | URL Path | Runtime Assets |
| :--- | :--- | :--- |
| `src/botler/static/images/brand/` | `/static/images/brand/` | `botler-emblem-256.webp`, flat SVG emblem & horizontal lockup alternatives |
| `src/botler/static/images/icons/` | `/static/images/icons/` | `botler-emblem-64.webp`, `128.webp`, `favicon.svg`, `favicon.ico`, `favicon-32x32.png`, `apple-touch-icon.png` |
| `src/botler/static/images/ui/` | `/static/images/ui/` | `header-optimized.webp`, `hero-backdrop-notext.webp`, `memory-prism-optimized.webp`, `connectors-hub-optimized.webp` |
| `src/botler/static/images/animated/` | `/static/images/animated/` | `animated_icon.webp`, `animated_logo_1.webp`, `animated_logo_2.webp` |

> **Media Standard:** Use 3D WebP visuals for emblems, hero banners, and animated hubs. Use flat Material 3-standard 24×24 SVG icons (`fill="currentColor"`) for navigation menus, toolbars, and controls so all UI icons adapt automatically to Dark, Light, Preset, and Custom themes.

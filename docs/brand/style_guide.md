# Botler Web Application Style Guide

Welcome to the official **Botler** Style Guide. This document establishes the visual identity, UI design principles, tokens, and component guidelines for Botler applications and integrations.

---

## 1. Brand Essence & Vision

**Botler** is an advanced AI agent that connects to diverse data sources through plugins, connectors, Model Context Protocol (MCP) servers, and specialized skills to surface clear insights grounded in real user data and context.

### Visual Aesthetic: High-Contrast Mission-Control
- **Atmosphere:** Deep command-center obsidian environments, rich high-contrast volumetric rim lighting, smoked glass refractions, and brushed titanium hardware.
- **Symbolism:** Interconnected modular nodes, luminous circuit pathways, and glowing telemetry traces representing plugins, connectors, and data integration.
- **Anchor:** The geometric bowtie-and-hexagon AI core emblem (`Botler Bowtie Hex Emblem`).

---

## 2. Color Palette & Multi-Theme Architecture

Botler's default identity is **Obsidian Mission-Control** (`data-theme="dark"`), paired with **Titanium Daylight** (`data-theme="light"`), built-in tactical presets (**Emerald Telemetry**, **Solar Command**), and a **Custom Theme** engine.

All component styles consume **semantic CSS variables** derived from RGB triplet tokens (`--color-primary-rgb`, `--color-secondary-rgb`) and base surface tokens, so switching or customizing a theme automatically recolors borders, smoked-glass rims, focus rings, active badges, glows, and flat UI icons without modifying component rules.

### Default Theme: Obsidian Mission-Control (`dark`)

| Token Name | Role | Value | Visual Use Cases |
| :--- | :--- | :--- | :--- |
| **Obsidian Navy** | Base Canvas (`--color-bg-canvas`) | `#070B14` | Application background, deep backdrop, workspace canvas |
| **Command Slate** | Surface / Card (`--color-bg-surface`) | `#0E1629` | Panels, sidebars, modular cards, elevated containers |
| **Electric Cyan** | Primary Accent (`--color-primary`) | `#00E5FF` (`0, 229, 255`) | Active status, focus rings, primary actions, connected nodes |
| **Luminous Violet** | Secondary Accent (`--color-secondary`) | `#7B61FF` (`123, 97, 255`) | Connector pipelines, processing/synthesis states, gradients |
| **Titanium White** | Core Typography (`--color-text-primary`) | `#E6EEF8` | Primary text, key readouts, critical iconography |
| **Glass Rim** | Subtle Edge (`--color-border-subtle`) | `rgba(230, 238, 248, 0.12)` | Hairline borders, smoked glass divider strokes |
| **Glow Cyan** | Active Rim Lighting | `rgba(var(--color-primary-rgb), 0.25)` | Active glow, rim lighting, telemetry pulse |
| **Glow Violet** | Synthesis Ambient Glow | `rgba(var(--color-secondary-rgb), 0.25)` | Processing state ambient glow |

### Built-In Theme Presets & Custom Themes

| Theme ID | Display Name | Base Mode | Primary Accent | Secondary Accent |
| :--- | :--- | :--- | :--- | :--- |
| `dark` | Obsidian Mission-Control (Default) | Dark (`#070B14`) | `#00E5FF` | `#7B61FF` |
| `light` | Titanium Daylight | Light (`#F3F6FB`) | `#0088A8` | `#6246EA` |
| `emerald` | Emerald Telemetry | Dark (`#06110E`) | `#10B981` | `#06B6D4` |
| `amber` | Solar Command | Dark (`#110D08`) | `#F59E0B` | `#FB7185` |
| `custom` | User Custom Theme | Dark or Light | Any hex (`--color-primary`) | Any hex (`--color-secondary`) |

> **Theme-Safe Contrast Rule:** Primary action buttons always derive text contrast from `--color-on-primary` (dark obsidian `#070B14` on bright accents, crisp white `#FFFFFF` on darker accents). Hero banners over 3D imagery always render inside a dedicated dark scrim (`--hero-scrim-*` + `--hero-text`) so overlaid typography stays legible in both Light and Dark themes.

---

## 3. Typography

| Role | Font Family | Weight | Tracking / Leading | Usage |
| :--- | :--- | :--- | :--- | :--- |
| **Heading** | `Anaheim` (Space Grotesk) | `700` (Bold) | Tight (`-0.02em`), 1.2 | Page titles, telemetry banners, module titles |
| **Body** | `Inter` | `400` (Regular), `500` (Medium) | Normal, 1.5 | General UI, explanations, input labels, tooltips |
| **Accent / Monospace** | `JetBrains Mono` | `400` (Regular), `700` (Bold) | Normal, 1.4 | Code blocks, MCP endpoints, latency, data IDs |

### Typographic Hierarchy Examples
- **H1:** `Anaheim` Bold | `32px` / `2rem` | `line-height: 1.2` | `Tracking -0.02em`
- **H2:** `Anaheim` Bold | `24px` / `1.5rem` | `line-height: 1.25` | `Tracking -0.01em`
- **H3:** `Anaheim` Bold | `18px` / `1.125rem` | `line-height: 1.3`
- **Body Primary:** `Inter` Regular | `14px` / `0.875rem` | `line-height: 1.5` | `#E6EEF8`
- **Body Muted:** `Inter` Regular | `13px` / `0.8125rem` | `line-height: 1.5` | `rgba(230, 238, 248, 0.65)`
- **Technical / Telemetry:** `JetBrains Mono` | `12px` / `0.75rem` | `#00E5FF`

---

## 4. Visual Media, Emblem & Material Iconography Guidelines

Botler intentionally pairs **3D volumetric imagery** for brand presence with **flat Material 3-standard icons** for functional navigation and UI controls:

1. **3D Volumetric Brand & Feature Imagery (Primary Visuals):**
   - Use the 3D **Botler Bowtie Hex Emblem** (`icons/botler-emblem-64.webp`, `128`, `256`) for application lockups, assistant avatars, and auth headers.
   - Use 3D volumetric WebP visuals (`ui/header-optimized.webp`, `ui/hero-backdrop-notext.webp`, `ui/memory-prism-optimized.webp`, `ui/connectors-hub-optimized.webp`) for hero banners and view headers.
   - Use lightweight animated 3D WebP assets (`animated/animated_icon.webp`, `animated/animated_logo_1.webp`, `animated/animated_logo_2.webp`) for active synthesis/processing indicators and live connector-hub status previews, always providing a static fallback when `prefers-reduced-motion: reduce` is active.
2. **Flat Material-Standard App & Menu Icons (Functional Controls):**
   - All navigation menu items, toolbar buttons, and system controls (Chat, Memory Vault, Models & Providers, Admin, Theme Picker, Sign Out, Reload, New Session) MUST use **flat Material 3-standard 24×24 SVG icons** (`fill="currentColor"`).
   - Never hardcode colors inside UI icon SVGs — inheriting `currentColor` guarantees crisp contrast across Dark, Light, Preset, and Custom themes.
3. **Emblem Integrity & Clear Space:**
   - Do not distort, stretch, or disassemble the bowtie-and-hexagon mark.
   - Maintain clear space around the emblem lockup and keep raw master JPEGs/GIFs in `docs/brand/source-assets/` (outside `src/`).

---

## 5. Design Tokens & CSS / Tailwind Implementation

### CSS Variables (`variables.css`)
```css
:root {
  /* Color Palette */
  --color-bg-canvas: #070B14;
  --color-bg-surface: #0E1629;
  --color-bg-glass: rgba(14, 22, 41, 0.75);
  
  --color-primary: #00E5FF;
  --color-secondary: #7B61FF;
  --color-accent-titanium: #E6EEF8;
  
  --color-text-primary: #E6EEF8;
  --color-text-muted: rgba(230, 238, 248, 0.68);
  --color-text-dim: rgba(230, 238, 248, 0.45);

  --color-border-subtle: rgba(230, 238, 248, 0.12);
  --color-border-active: rgba(0, 229, 255, 0.45);
  --color-border-secondary: rgba(123, 97, 255, 0.35);

  /* Elevation & Glow Effects */
  --glow-cyan-subtle: 0 0 12px rgba(0, 229, 255, 0.15);
  --glow-cyan-strong: 0 0 20px rgba(0, 229, 255, 0.35);
  --glow-violet-subtle: 0 0 12px rgba(123, 97, 255, 0.15);
  
  /* Typography */
  --font-heading: "Anaheim", "Space Grotesk", sans-serif;
  --font-body: "Inter", sans-serif;
  --font-mono: "JetBrains Mono", monospace;

  /* Corner Radii */
  --radius-sm: 4px;
  --radius-md: 8px;
  --radius-lg: 12px;
  --radius-xl: 16px;
}

```

### Tailwind Config Extension (`tailwind.config.js`)

```javascript
module.exports = {
  theme: {
    extend: {
      colors: {
        botler: {
          canvas: '#070B14',
          surface: '#0E1629',
          primary: '#00E5FF',
          secondary: '#7B61FF',
          titanium: '#E6EEF8',
          glass: 'rgba(14, 22, 41, 0.75)',
        }
      },
      fontFamily: {
        heading: ['Anaheim', 'Space Grotesk', 'sans-serif'],
        body: ['Inter', 'sans-serif'],
        mono: ['JetBrains Mono', 'monospace'],
      },
      boxShadow: {
        'glow-cyan': '0 0 16px rgba(0, 229, 255, 0.25)',
        'glow-violet': '0 0 16px rgba(123, 97, 255, 0.25)',
        'glass-rim': 'inset 0 1px 0 0 rgba(230, 238, 248, 0.12)',
      }
    }
  }
}

```

---

## 6. UI Components & Interaction Patterns

### A. Modular Cards & Smoked-Glass Panels

* **Styling:** `background: var(--color-bg-glass); backdrop-filter: blur(12px); border: 1px solid var(--color-border-subtle);`
* **Hover/Active:** Transform with light rim illumination, `border-color: var(--color-border-active)`, and `box-shadow: var(--glow-cyan-subtle)`.
* **Connector Nodes:** When representing plugins or MCP servers, use an integrated connection badge: small glowing cyan dot for `ONLINE / CONNECTED`, violet pulse for `SYNCING`.

### B. Buttons & Actions

* **Primary Action:** Solid Electric Cyan (`#00E5FF`) with dark obsidian text (`#070B14`). High contrast, crisp focus outline.
* **Secondary / Ghost Action:** Command Slate background (`#0E1629`), hairline border (`rgba(0, 229, 255, 0.35)`), Titanium White text (`#E6EEF8`).
* **Interactive Monospace Badges:** Monospace text in small pills (`JetBrains Mono`, 11px) with subtle background tint, ideal for data sources: `[ mcp://github ]`, `[ plugin://slack ]`.

### C. Status Indicators & Micro-Telemetry

* **Live / Active:** Cyan `#00E5FF` pulse or indicator.
* **Processing / Synthesis:** Luminous Violet `#7B61FF` wave or indicator.
* **Idle / Dormant:** Dim Titanium White `rgba(230, 238, 248, 0.4)`.

---

## 7. Voice, Tone & Copywriting Guidelines

Botler is a research and execution partner that connects dots across diverse enterprise and personal data sources.

| Attribute | Principle | Example |
| --- | --- | --- |
| **Direct & Technical** | Avoid fluff or patronizing conversational filler; answer instantly with substance. | *Do:* "Connected 4 MCP servers. Found 3 cross-references in Slack and Notion."<br>

<br>*Don't:* "Aww, let's see what we can find across your apps today!" |
| **Data-Grounded** | Always surface the exact sources, timestamps, and confidence boundaries. | *Do:* "Synthesizing data from GitHub (#142) and Jira (BOT-401)..."<br>

<br>*Don't:* "I looked everywhere and found the issue." |
| **Actionable & Ready** | Focus on building, automating, and connecting workflows. | *Do:* "Run connector test", "Synchronize MCP schema"<br>

<br>*Don't:* "Click here to proceed" |

---

## 8. Visual Do's & Don'ts

### DO

* Default to the high-contrast dark command-center foundation (`#070B14` + `#0E1629`), while supporting Light, Preset, and Custom themes via semantic CSS tokens (`--color-primary-rgb`, `--color-secondary-rgb`).
* Use 3D volumetric WebP imagery for brand emblems, hero banners, and animated synthesis/connector visuals, paired with flat Material-standard `currentColor` SVG icons for menus and controls.
* Use smoked glass, thin brushed titanium borders, and theme-derived rim lighting.
* Label and ground every node, plugin, and server with explicit technical telemetry (`mcp://...`, `vault://...`, `inference://...`).
* Honor `prefers-reduced-motion: reduce` by swapping animated WebPs to static WebP fallbacks.

### DON'T

* Do not hardcode hex colors in component CSS or SVG menu icons — always use semantic theme variables and `currentColor`.
* Do not use cute robot characters, cartoon mascots, or whimsical illustrations.
* Do not stretch or distort the Bowtie Hex Emblem.
* Do not ship multi-megabyte raw JPEGs/GIFs inside `src/botler/static/` — keep masters in `docs/brand/source-assets/` and serve optimized WebP/SVG runtime assets.
* Do not introduce cluttered layouts; keep everything modular, tabular, and node-based.


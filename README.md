---
title: Scraper
tags: []
type: note
project: Scraper
status: tutti
created: 2026-03-07
modified: 2026-03-12
---
# Scraper

**Automated corpus collection infrastructure for large-scale public dataset acquisition in applied research.**

## Problem

Systematic research on administrative adjudication, occupational safety enforcement, and voluntary compliance programs requires access to decision corpora and enforcement records at scales that exceed what manual download or single-request methods can produce. The Board of Veterans' Appeals publishes over 1.19 million decisions spanning 2010 through 2025. OSHA's public enforcement database contains 1.46 million establishment-level inspection records from 2021 through 2024. VPP program data is distributed across paginated public listings with no bulk export option. These datasets are individually accessible through public web interfaces, but no agency provides a single-file download at corpus scale.

Scraper addresses this gap as a configurable, fault-tolerant collection layer that navigates paginated and dynamically loaded public web content, extracts structured records, deduplicates at the item level, and persists results to a local SQLite store for downstream analysis.

## What It Does

- Collects structured data from JavaScript-rendered public web pages using headless Chromium via Playwright, handling infinite scroll, lazy loading, and dynamic DOM insertion
- Applies a multi-selector fallback strategy per source, trying progressively less specific CSS selectors until one returns results above a configurable threshold, so that routine site redesigns do not halt collection
- Deduplicates collected items using perceptual hashing (imagehash), preventing redundant storage when the same record or media asset appears across sessions or pages
- Logs every collection run to a SQLite database with session metadata, selector performance, and item counts, producing a queryable audit trail for each corpus
- Runs automated health checks against all configured sources, returning structured JSON with per-source status (OK, WARNING, CRITICAL), selector used, result count, and response time
- Supports optional CLIP-based auto-labeling (OpenCLIP) and quality filtering (OpenCV) for media-heavy corpora where content classification is needed before manual review
- Integrates with n8n workflow automation and Telegram alerting for unattended scheduled collection on headless servers

## Technical Details

| Attribute | Value |
|-----------|-------|
| Language | Python 3 |
| Browser engine | Playwright (Chromium, headless) |
| Storage | SQLite (media table, scrape_sessions table, scraper_health table) |
| Deduplication | Perceptual hashing via imagehash + Pillow |
| Optional ML | OpenCLIP (auto-labeling), OpenCV + NumPy (quality scoring) |
| Logging | Python logging module, file + console, structured format |
| Health output | JSON (machine-parseable) or formatted text (human-readable) |
| Exit codes | 0 = all sources OK, 1 = warnings, 2 = critical failures |

## Installation

### Required dependencies

```bash
pip install playwright pillow imagehash
playwright install chromium
```

### Optional dependencies

```bash
# Auto-labeling (CLIP-based content classification)
pip install torch open-clip-torch

# Quality filtering (blur detection, resolution scoring)
pip install opencv-python numpy
```

### Verify installation

```bash
python test_scraper_v2.py
```

This checks all imports, validates the database schema (media, scrape_sessions, scraper_health tables), and optionally runs a live scrape test and full health check.

## Usage

### Corpus collection

```bash
# Scrape URLs for a query term
python MediaScraper_Playwright_V2.py scrape --query "mountain sunset" --scrolls 3

# Download a batch of collected items
python MediaScraper_Playwright_V2.py download --batch 50

# View collection statistics
python MediaScraper_Playwright_V2.py stats
```

### Health monitoring

```bash
# Manual health check (formatted output)
python MediaScraper_Playwright_V2.py health

# JSON output for automation pipelines
python health_check.py --json

# Quiet mode (output only if issues detected)
python health_check.py --quiet

# Check specific sources
python health_check.py --sources unsplash pexels
```

### Configuration

Edit `DEFAULT_CONFIG` in `MediaScraper_Playwright_V2.py`:

```python
DEFAULT_CONFIG = {
    "output_dir": "./MediaLibrary",
    "batch_size": 50,
    "scroll_pause": 1.5,
    "page_timeout": 30000,
    "quality_threshold": 0.5,
    "auto_label": True,
    "organize_by": "category",
    "headless": True,
    "min_results_threshold": 5,
}
```

Source-specific thresholds and selector chains are defined in `SOURCES` and `SELECTOR_STRATEGIES` dictionaries in the same file.

### Automation

**n8n workflow (recommended):** Execute health check on schedule, parse JSON output, route alerts to Telegram based on severity.

**Cron:**

```bash
0 6 * * * cd /path/to/scraper && python3 health_check.py --json >> health_check.log 2>&1
```

**Windows Task Scheduler:** Create a basic task with daily trigger, action set to `python health_check.py --json`.

## Use Cases

**BVA Decision Corpus.** Collection infrastructure for the Board of Veterans' Appeals decision archive (1.19 million decisions, 2010-2025). The multi-selector fallback accommodates periodic changes to the VA's public-facing search interface without requiring manual selector updates between collection runs.

**OSHA Enforcement Dataset.** Bulk retrieval of establishment-level inspection records from OSHA's public enforcement database (1.46 million records, 2021-2024). Session-level logging and deduplication ensure that incremental collection across multiple runs produces a clean, non-redundant dataset for misclassification analysis.

**VPP Program Data.** Collection of Voluntary Protection Programs site listings and program metadata from paginated federal web interfaces that lack bulk export. Health monitoring detects when page structure changes break collection before data gaps accumulate.

## Technical Notes

**Input.** Query terms, source configuration, and selector strategies defined in `MediaScraper_Playwright_V2.py`. Health check parameters accepted via CLI arguments.

**Output.** SQLite database (`media_library.db`) containing collected items with metadata, session logs, and health check history. Structured log file (`media_scraper.log`). Optional JSON health reports to stdout.

**Dependencies.**

| Package | Role | Required |
|---------|------|----------|
| playwright | Headless browser automation | Yes |
| pillow | Image processing | Yes |
| imagehash | Perceptual hash deduplication | Yes |
| torch | CLIP model runtime | No |
| open-clip-torch | Content auto-labeling | No |
| opencv-python | Quality scoring, blur detection | No |
| numpy | Array operations for CV | No |

**Language.** Python 3. No compiled extensions beyond optional ML dependencies.

**Key files.**

| File | Purpose |
|------|---------|
| MediaScraper_Playwright_V2.py | Main scraper with multi-selector fallback, database management, health checks |
| health_check.py | Standalone health monitoring script with JSON and human-readable output |
| test_scraper_v2.py | Integration test suite: dependency checks, schema validation, live scrape test |

## Limitations and Scope

- Designed for public, freely accessible web content. Does not bypass authentication, CAPTCHAs, or access controls.
- Selector strategies are defined per source. Adding a new source requires writing a new selector chain and scraper class. There is no automatic selector discovery.
- Depends on Chromium via Playwright, which requires roughly 300-400 MB of RAM per browser instance. Not suited for environments with severe memory constraints.
- Health checks test source availability and selector validity. They do not verify data quality, completeness, or representativeness of the resulting corpus.
- Optional CLIP labeling requires GPU-capable hardware for reasonable throughput. CPU inference works but is slow on large batches.
- Collection rate is bounded by scroll timing, page load speed, and source-side rate limits. This tool does not attempt to circumvent rate limiting.
- Current source configuration targets media repositories (Unsplash, Pexels, Pixabay). Adaptation to document-oriented sources (e.g., federal decision archives) requires custom scraper subclasses following the existing pattern.

## Citation

Calvin Vernon (2026). Scraper: Automated corpus collection infrastructure for large-scale public dataset acquisition in applied research.

## Author

Calvin Vernon, PsyD, CSP
Research Affiliate, Touro University Worldwide
https://orcid.org/0009-0005-9900-1613 | calvin@opsartica.com | https://github.com/opsarticaDev

## License

MIT License. See [LICENSE](LICENSE).

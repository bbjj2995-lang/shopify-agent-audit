# shopify-agent-audit

English | [简体中文](README_ZH.md)

A deterministic Python CLI that audits a Shopify store's public static HTML and feeds to see what AI shopping agents (Meta Muse, ChatGPT Shopping, Perplexity, Google AI Mode, Claude) can actually read, then outputs a Markdown + standalone HTML diagnostic report along with **bilingual (EN + ZH) ready-to-paste fix prompts** for your own coding agent.

No LLM API keys, no headless browser, and no Shopify admin login required.

![Sample HTML report](docs/report-preview.png)

## Why

Most Shopify themes look fine to human shoppers while hiding key purchase facts from static crawlers:

- Specs and sizing tables baked into PNG infographics with empty `alt` tags
- Product reviews loaded exclusively via client-side JS (leaving `0` reviews in initial HTML)
- Missing `shippingDetails`, `hasMerchantReturnPolicy`, or `gtin` in `JSON-LD`
- `/agents.md` returning an HTTP 200 HTML soft-404 instead of plain Markdown
- Cloudflare / WAF rules or `X-Robots-Tag: noai` silently blocking bots

This tool checks those static-layer issues in a few seconds and produces a 100-point breakdown plus copy-paste patches using the store's actual detected currency, theme, review app, and policy text.

## Install & Usage

Requires Python 3.10+. Only two dependencies: `requests` and `beautifulsoup4`.

```bash
pip install -r requirements.txt
# or install as a CLI command:
pip install .
```

Run an audit:

```bash
# English report (Markdown + standalone HTML)
python audit.py https://your-store.com --lang en

# Chinese report (default)
python audit.py https://your-store.com
```

Outputs `diagnosis_<domain>.md` and `diagnosis_<domain>.html` in the current directory. Open the `.html` file in a browser to inspect or print to PDF.

### Common Options

```bash
# Compare multiple stores side by side
python audit.py https://your-store.com https://competitor.com --lang en

# Audit 10 products and also export structured JSON
python audit.py https://your-store.com -n 10 --lang en --json report.json

# Skip /products.json and audit specific product URLs directly
python audit.py https://your-store.com -n 0 --product-url https://your-store.com/products/flagship-item

# Use as a CI quality gate (exits with code 1 on failure)
python audit.py https://your-store.com --min-score 80 --fail-on-p0

# Markdown only
python audit.py https://your-store.com --no-html -o report.md
```

## What It Checks (100-Point Rubric)

| Dimension | Points | Checks |
| :--- | :---: | :--- |
| **Crawl & Access** | 20 | `/robots.txt` for 7 AI bots (RFC 9309 `*` / `$`), WAF/password/`noindex`/`noai` blocks, `/sitemap.xml`, `/agents.md`, `/llms.txt` (catches HTML soft-404s) |
| **Structured Product Data** | 25 | `/products.json` (with `/sitemap.xml` + single-product `.json` fallback), `JSON-LD` (`@graph`, `ProductGroup`, `mainEntity`, 11 fields), multi-currency-aware price sync |
| **Content & Spec Readability** | 25 | Infographic-heavy / size-chart image trap detection (filters out Shipping/Returns `<details>` accordions), image `alt` coverage, plain-text spec tables, `FAQPage` / FAQ sections |
| **Decision & Trust Signals** | 20 | Homepage `Organization` / `OnlineStore` schema + `sameAs` links, static HTML review visibility, 4 standard Shopify policy pages (body-only timeframe check), clean URL handles & variant names |
| **Meta & Hygiene** | 10 | Canonical URL, OpenGraph tags, meta description length |

Every report also includes:

- **Agent View**: shows the exact fields a static crawler extracts from your flagship product, with missing fields highlighted.
- **Meta Muse Readiness Check**: checks `Meta-ExternalAgent` access, Shop Pay in-chat checkout signals, Shopify `product_type` coverage, key specs within the first 6,000 description characters, descriptive titles, and variant-specific image mapping.
- **Bilingual Agent Handoff Work Orders (EN + ZH)**: two copy-paste prompts (each with a one-click copy button in HTML) pre-filled with detected theme, review app, currency, and missing fields, split into **Track A** (theme `.liquid` patches), **Track B** (Shopify Admin/app settings), and **Track C** (facts to confirm before writing code).

## Tests

```bash
python -m unittest -v test_audit.py
```

## Known Limits

Static HTTP checks are fast and reproducible, which also defines their boundaries:

- Does not run JavaScript or solve Cloudflare / WAF challenges (flags them as P0 blockers instead).
- Does not run OCR or vision models on images (uses text/image ratio, missing `alt`, and spec/size-chart filename heuristics).
- Does not query live ChatGPT or Perplexity rankings.
- Does not test interactive checkout friction (guest checkout, Shop Pay, CAPTCHA).

## License

MIT

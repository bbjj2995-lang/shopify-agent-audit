#!/usr/bin/env python3
"""
shopify-agent-audit: Deterministic static HTTP AI-readiness diagnostic for Shopify stores.
Evaluates 5 dimensions (100-point rubric) with concurrent fetching, brand entity & tech
fingerprinting, infographic-spec trap detection, Agent View simulation, multi-store
comparison, CI gating, and three-track AI Agent handoff prompts.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime as dt
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

DEFAULT_USER_AGENT = "Mozilla/5.0 (compatible; ShopifyAgentAudit/2.1)"

AI_BOTS = [
    "OAI-SearchBot",
    "GPTBot",
    "ChatGPT-User",
    "PerplexityBot",
    "ClaudeBot",
    "Google-Extended",
    "Applebot-Extended",
    "Meta-ExternalAgent",
    "Meta-ExternalFetcher",
]

POLICY_PATHS = {
    "Shipping Policy": "/policies/shipping-policy",
    "Refund Policy": "/policies/refund-policy",
    "Privacy Policy": "/policies/privacy-policy",
    "Terms of Service": "/policies/terms-of-service",
}

GTIN_KEYS = ("gtin", "gtin8", "gtin12", "gtin13", "gtin14", "isbn")

WAF_SIGNATURES = (
    "cf-browser-verification",
    "challenge-platform",
    "just a moment...",
    "attention required! | cloudflare",
    "checking your browser before accessing",
    "ddos-guard",
    "perimeterx",
    "akamai",
)

SPEC_KEYWORD_PATTERN = re.compile(
    r"\b("
    r"dimensions?|weight|material|materials|size|sizing|capacity|voltage|wattage|"
    r"battery|compatible|compatibility|warranty|specs?|specifications?|fabric|"
    r"cotton|polyester|stainless|aluminum|waterproof|ipx?\d|cm|mm|inch|inches|kg|lbs|oz|ml"
    r")\b|尺寸|重量|材质|规格|参数|适用|兼容|保修|尺码|容量|面料|防水",
    re.IGNORECASE,
)

NON_SPEC_SUMMARY_PATTERN = re.compile(
    r"\b(shipping|delivery|returns?|refund|exchange|contact|privacy|terms|newsletter|share|reviews?)\b"
    r"|配送|运费|退换|退货|联系|隐私|条款|评论",
    re.IGNORECASE,
)

SPEC_IMAGE_TRAP_PATTERN = re.compile(
    r"(size[-_ ]?chart|sizing|spec[-_ ]?sheet|specs?|dimension|measurement|comparison|compare|diagram|chart|table|guide)"
    r"|尺码表|尺寸图|参数表|规格图|对比图",
    re.IGNORECASE,
)

POLICY_NUMBER_PATTERN = re.compile(
    r"(\b\d+\s*(?:-\s*\d+\s*)?(?:business\s+)?(?:days?|weeks?|months?|hours?)\b|"
    r"free\s+shipping|within\s+\d+|"
    r"\d+\s*天|\d+\s*个工作日|包邮|免运费)",
    re.IGNORECASE,
)

RETURN_DAYS_PATTERN = re.compile(
    r"\b(\d{1,3})\s*(?:-|\s)?day(?:s)?\b|\bwithin\s+(\d{1,3})\s+days?\b|(\d{1,3})\s*天内?退",
    re.IGNORECASE,
)

FAQ_HEADING_PATTERN = re.compile(
    r"\b(faq|frequently\s+asked|questions?\s*&\s*answers?|q&a)\b|常见问题|问答",
    re.IGNORECASE,
)

SOCIAL_DOMAINS = (
    "instagram.com",
    "youtube.com",
    "youtu.be",
    "tiktok.com",
    "facebook.com",
    "x.com",
    "twitter.com",
    "linkedin.com",
    "pinterest.com",
    "trustpilot.com",
)

REVIEW_APP_PATTERNS = {
    "Judge.me": re.compile(r"judge\.me|jdgm", re.I),
    "Loox": re.compile(r"loox\.io|loox-rating", re.I),
    "Yotpo": re.compile(r"yotpo\.com|yotpo-widget", re.I),
    "Okendo": re.compile(r"okendo\.io|oke-reviews", re.I),
    "Stamped": re.compile(r"stamped\.io|stamped-product-reviews", re.I),
    "Reviews.io": re.compile(r"reviews\.io|reviewsio", re.I),
    "Junip": re.compile(r"juniphq\.com|junip-product", re.I),
}

PAYMENT_PATTERNS = {
    "Shop Pay": re.compile(r"shop[-_ ]?pay|shopify-payment-button", re.I),
    "Apple Pay": re.compile(r"apple[-_ ]?pay", re.I),
    "PayPal": re.compile(r"paypal", re.I),
    "Google Pay": re.compile(r"google[-_ ]?pay|gpay", re.I),
}


@dataclass
class CheckItem:
    category: str
    name: str
    status: str  # PASS, WARN, FAIL, SKIP
    detail: str
    fix: str = ""
    dimension: str = "crawl_access"
    fix_id: str = ""
    priority: str = "P1"  # P0, P1, P2


@dataclass
class SiteContext:
    theme_name: str | None = None
    currency: str | None = None
    review_apps: list[str] = field(default_factory=list)
    payment_methods: list[str] = field(default_factory=list)
    has_org_schema: bool = False
    org_same_as: list[str] = field(default_factory=list)
    footer_social_links: list[str] = field(default_factory=list)
    has_search_action: bool = False
    return_days_extracted: int | None = None
    shipping_snippet: str = ""
    robots_meta_blocked: bool = False


@dataclass
class ProductAudit:
    title: str
    url: str
    http_status: int | None = None
    waf_blocked: bool = False
    robots_blocked_meta: bool = False
    dirty_url_handle: bool = False
    catalog_prices: list[str] = field(default_factory=list)
    catalog_currency: str | None = None
    catalog_variant_count: int | None = None
    catalog_product_type: str = ""
    variant_image_mapped: bool | None = None
    muse_title_clear: bool = True
    muse_top6k_specs_ok: bool = True
    catalog_sku_present: bool | None = None
    catalog_barcode_present: bool | None = None
    variant_naming_issue: bool = False
    jsonld_found: bool = False
    jsonld_broken_blocks: int = 0
    jsonld_offer_count: int = 0
    jsonld_fields: dict[str, bool] = field(default_factory=dict)
    jsonld_brand: str = ""
    jsonld_prices: list[str] = field(default_factory=list)
    jsonld_currencies: list[str] = field(default_factory=list)
    jsonld_availability: str = ""
    price_mismatch: bool = False
    currency_mismatch_suspected: bool = False
    word_count: int = 0
    body_word_count: int = 0
    main_word_count: int = 0
    image_count: int = 0
    missing_alt_count: int = 0
    missing_alt_samples: list[str] = field(default_factory=list)
    spec_image_traps: list[str] = field(default_factory=list)
    has_table: bool = False
    has_details: bool = False
    has_spec_keywords: bool = False
    has_faq: bool = False
    image_heavy_flag: bool = False
    has_static_reviews: bool = False
    review_count: int | None = None
    rating_value: float | None = None
    has_canonical: bool = False
    has_og_meta: bool = False
    meta_desc_ok: bool = False
    notes: list[str] = field(default_factory=list)


@dataclass
class DimensionScore:
    key: str
    name_zh: str
    name_en: str
    score: int
    max_score: int
    status: str  # PASS, WARN, FAIL
    summary_zh: str
    summary_en: str


@dataclass
class AuditScorecard:
    total_score: int
    grade: str  # A, B, C, D
    dimensions: list[DimensionScore]
    pass_count: int
    warn_count: int
    fail_count: int


def normalize_base_url(raw_url: str) -> str:
    raw_url = raw_url.strip()
    if not raw_url:
        raise ValueError("Store URL cannot be empty.")
    if not re.match(r"^https?://", raw_url, re.IGNORECASE):
        raw_url = "https://" + raw_url
    parsed = urlparse(raw_url)
    if not parsed.netloc:
        raise ValueError(f"Invalid URL: {raw_url}")
    return f"{parsed.scheme}://{parsed.netloc}"


def create_session(user_agent: str = DEFAULT_USER_AGENT) -> requests.Session:
    """Create a requests.Session with conservative retry/backoff for transient 5xx/network glitches."""
    sess = requests.Session()
    sess.headers.setdefault("User-Agent", user_agent)
    retry = Retry(
        total=2,
        connect=2,
        read=1,
        backoff_factor=0.5,
        status_forcelist=(502, 503, 504),
        allowed_methods=frozenset(["GET", "HEAD"]),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=12, pool_maxsize=12)
    sess.mount("http://", adapter)
    sess.mount("https://", adapter)
    return sess


def fetch_url(
    session: requests.Session,
    url: str,
    timeout: int = 12,
    accept: str | None = None,
) -> tuple[requests.Response | None, str | None]:
    headers = {}
    if accept:
        headers["Accept"] = accept
    connect_timeout = min(6, timeout)
    try:
        resp = session.get(
            url,
            timeout=(connect_timeout, timeout),
            allow_redirects=True,
            headers=headers,
        )
        return resp, None
    except requests.RequestException as exc:
        return None, str(exc)


def detect_waf_block(resp: requests.Response | None) -> tuple[bool, str]:
    """Detect Cloudflare / WAF bot challenges or aggressive 403/429 blocks."""
    if resp is None:
        return False, ""
    status = resp.status_code
    headers_lower = {k.lower(): str(v).lower() for k, v in (resp.headers or {}).items()}
    body_sample = (resp.text or "")[:4000].lower()

    if status in (403, 429, 503):
        if "cf-mitigated" in headers_lower or "cloudflare" in headers_lower.get("server", ""):
            if any(sig in body_sample for sig in WAF_SIGNATURES) or status in (403, 429):
                return True, f"Cloudflare/WAF block (HTTP {status})"
        if any(sig in body_sample for sig in WAF_SIGNATURES):
            return True, f"WAF bot challenge (HTTP {status})"
        if status in (403, 429):
            return True, f"Access denied / rate-limited (HTTP {status})"
    elif status == 200 and any(
        sig in body_sample
        for sig in ("cf-browser-verification", "challenge-platform", "just a moment...")
    ):
        return True, "Cloudflare JS challenge page (HTTP 200)"
    return False, ""


def detect_robots_meta_block(resp: requests.Response | None, soup: BeautifulSoup | None = None) -> bool:
    """Detect page-level X-Robots-Tag or <meta name='robots'> noindex/noai directives."""
    if resp is None:
        return False
    x_robots = str((resp.headers or {}).get("X-Robots-Tag") or "").lower()
    if any(tok in x_robots for tok in ("noindex", "noai", "noimageai")):
        return True
    if soup is not None:
        for meta in soup.find_all("meta", attrs={"name": re.compile(r"^(robots|googlebot|gptbot|oai-searchbot)$", re.I)}):
            content = str(meta.get("content") or "").lower()
            if any(tok in content for tok in ("noindex", "noai", "noimageai")):
                return True
    return False


def parse_robots_rules(robots_text: str) -> dict[str, list[tuple[str, str]]]:
    """Parse robots.txt into {lowercased_user_agent: [(directive, path), ...]}."""
    groups: dict[str, list[tuple[str, str]]] = {}
    current_agents: list[str] = []
    seen_rule_in_group = False

    for raw_line in robots_text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip()

        if key == "user-agent":
            if seen_rule_in_group:
                current_agents = []
                seen_rule_in_group = False
            agent = value.lower()
            current_agents.append(agent)
            groups.setdefault(agent, [])
        elif key in ("allow", "disallow") and current_agents:
            seen_rule_in_group = True
            for agent in current_agents:
                groups[agent].append((key, value))

    return groups


def _robots_rule_matches(rule_path: str, target_path: str) -> bool:
    pattern = re.escape(rule_path).replace(r"\*", ".*")
    if pattern.endswith(r"\$"):
        pattern = pattern[:-2] + "$"
    return re.match(pattern, target_path) is not None


def _is_path_allowed_from_groups(
    groups: dict[str, list[tuple[str, str]]], bot_name: str, path: str = "/"
) -> tuple[bool, str]:
    bot_key = bot_name.lower()
    if bot_key in groups:
        rules = groups[bot_key]
        matched_group = bot_name
    elif "*" in groups:
        rules = groups["*"]
        matched_group = "*"
    else:
        return True, "No matching rule (allowed by default)"

    best_len = -1
    best_directive = "allow"
    for directive, rule_path in rules:
        if rule_path == "":
            if directive == "disallow" and best_len < 0:
                best_directive = "allow"
            continue
        if _robots_rule_matches(rule_path, path):
            rule_len = len(rule_path)
            if rule_len > best_len or (rule_len == best_len and directive == "allow"):
                best_len = rule_len
                best_directive = directive

    allowed = best_directive == "allow"
    reason = f"Matched group `{matched_group}` ({best_directive.upper()} on `{path}`)"
    return allowed, reason


def is_path_allowed(robots_text: str, bot_name: str, path: str = "/") -> tuple[bool, str]:
    """Evaluate whether `bot_name` is allowed to crawl `path` under RFC 9309 longest-match rules."""
    return _is_path_allowed_from_groups(parse_robots_rules(robots_text), bot_name, path)


is_root_allowed = is_path_allowed


def check_robots(session: requests.Session, base_url: str, timeout: int) -> list[CheckItem]:
    url = urljoin(base_url, "/robots.txt")
    resp, err = fetch_url(session, url, timeout=timeout)
    if err or resp is None:
        return [
            CheckItem(
                "Crawlers",
                "AI Bot Access (/robots.txt)",
                "FAIL",
                f"Request failed: {err}",
                "Verify the domain is reachable without aggressive bot blocking.",
                dimension="crawl_access",
                fix_id="robots_blocked",
                priority="P0",
            )
        ]

    waf_hit, waf_reason = detect_waf_block(resp)
    if waf_hit:
        return [
            CheckItem(
                "Crawlers",
                "AI Bot Access (/robots.txt)",
                "FAIL",
                f"Blocked by WAF on /robots.txt: {waf_reason}.",
                "Allowlist verified AI search/shopping bots in Cloudflare/WAF rules.",
                dimension="crawl_access",
                fix_id="waf_blocked",
                priority="P0",
            )
        ]

    if resp.status_code != 200:
        return [
            CheckItem(
                "Crawlers",
                "AI Bot Access (/robots.txt)",
                "WARN",
                f"HTTP {resp.status_code} (no readable robots.txt).",
                "Ensure Shopify serves a valid /robots.txt.",
                dimension="crawl_access",
                fix_id="robots_blocked",
                priority="P1",
            )
        ]

    groups = parse_robots_rules(resp.text)
    blocked_bots: list[str] = []
    for bot in AI_BOTS:
        blocked_paths = []
        for test_path in ("/", "/products/"):
            allowed, _ = _is_path_allowed_from_groups(groups, bot, test_path)
            if not allowed:
                blocked_paths.append(test_path)
        if blocked_paths:
            blocked_bots.append(f"{bot} ({', '.join(blocked_paths)})")

    if blocked_bots:
        return [
            CheckItem(
                "Crawlers",
                "AI Bot Access (/robots.txt)",
                "FAIL",
                "Blocked bots: " + "; ".join(blocked_bots),
                "Review `templates/robots.txt.liquid` and allow AI search/shopping bots on `/` and `/products/`.",
                dimension="crawl_access",
                fix_id="robots_blocked",
                priority="P0",
            )
        ]
    return [
        CheckItem(
            "Crawlers",
            "AI Bot Access (/robots.txt)",
            "PASS",
            f"All {len(AI_BOTS)} checked AI bots are allowed on `/` and `/products/`.",
            dimension="crawl_access",
        )
    ]


def _extract_store_currency_hint(html: str) -> str | None:
    """Extract Shopify active currency from Shopify-specific JS or OG meta tags (avoiding 3P scripts)."""
    if not html:
        return None
    patterns = [
        r'Shopify\.currency\s*=\s*\{[^}]*"active"\s*:\s*"([A-Z]{3})"',
        r'property=["\']og:price:currency["\'][^>]*content=["\']([A-Z]{3})["\']',
        r'content=["\']([A-Z]{3})["\'][^>]*property=["\']og:price:currency["\']',
        r'itemprop=["\']priceCurrency["\'][^>]*content=["\']([A-Z]{3})["\']',
    ]
    for pat in patterns:
        m = re.search(pat, html)
        if m:
            return m.group(1).upper()
    return None


def _extract_theme_and_apps(html: str, ctx: SiteContext) -> None:
    if not html:
        return
    if not ctx.theme_name:
        m = re.search(r'Shopify\.theme\s*=\s*\{[^}]*"name"\s*:\s*"([^"]+)"', html)
        if m:
            ctx.theme_name = m.group(1).strip()
    for app_name, pat in REVIEW_APP_PATTERNS.items():
        if app_name not in ctx.review_apps and pat.search(html):
            ctx.review_apps.append(app_name)
    for pay_name, pat in PAYMENT_PATTERNS.items():
        if pay_name not in ctx.payment_methods and pat.search(html):
            ctx.payment_methods.append(pay_name)


def _extract_homepage_entity_signals(soup: BeautifulSoup, ctx: SiteContext) -> None:
    """Extract Organization/OnlineStore JSON-LD, sameAs, SearchAction, and footer social links."""
    scripts = soup.find_all("script", attrs={"type": re.compile(r"application/ld\+json", re.I)})
    for script in scripts:
        raw = (script.string or script.get_text() or "").strip()
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            continue
        for obj in _iter_jsonld_objects(parsed):
            if _node_has_type(obj, ("Organization", "OnlineStore", "Brand", "Store")):
                ctx.has_org_schema = True
                same_as = obj.get("sameAs")
                if isinstance(same_as, str) and same_as.strip():
                    if same_as.strip() not in ctx.org_same_as:
                        ctx.org_same_as.append(same_as.strip())
                elif isinstance(same_as, list):
                    for link in same_as:
                        if isinstance(link, str) and link.strip() and link.strip() not in ctx.org_same_as:
                            ctx.org_same_as.append(link.strip())
            if _node_has_type(obj, ("WebSite",)) and obj.get("potentialAction"):
                ctx.has_search_action = True

    footer = soup.find("footer") or soup
    for a in footer.find_all("a", href=True):
        href = str(a["href"]).strip()
        low = href.lower()
        if low.startswith("http") and any(dom in low for dom in SOCIAL_DOMAINS):
            if href not in ctx.footer_social_links:
                ctx.footer_social_links.append(href)


def check_homepage_and_brand(
    session: requests.Session, base_url: str, timeout: int
) -> tuple[list[CheckItem], SiteContext]:
    """Check storefront homepage for WAF/password/noindex, tech fingerprints, and brand entity."""
    ctx = SiteContext()
    resp, err = fetch_url(session, base_url, timeout=timeout)
    if err or resp is None:
        return (
            [
                CheckItem(
                    "Crawlers",
                    "Storefront & WAF Accessibility (/)",
                    "FAIL",
                    f"Homepage fetch failed: {err}",
                    "Verify DNS/TLS and firewall rules allow static HTTP crawlers.",
                    dimension="crawl_access",
                    fix_id="waf_blocked",
                    priority="P0",
                )
            ],
            ctx,
        )

    waf_hit, waf_reason = detect_waf_block(resp)
    if waf_hit:
        return (
            [
                CheckItem(
                    "Crawlers",
                    "Storefront & WAF Accessibility (/)",
                    "FAIL",
                    f"Homepage intercepted: {waf_reason}. AI shopping agents cannot read static HTML.",
                    "Relax Cloudflare Bot Fight Mode / WAF challenges for verified AI crawlers.",
                    dimension="crawl_access",
                    fix_id="waf_blocked",
                    priority="P0",
                )
            ],
            ctx,
        )

    if "/password" in urlparse(str(getattr(resp, "url", "") or "")).path.lower():
        return (
            [
                CheckItem(
                    "Crawlers",
                    "Storefront & WAF Accessibility (/)",
                    "FAIL",
                    "Storefront redirected to `/password` (password-protected).",
                    "Remove storefront password before expecting AI agents to index products.",
                    dimension="crawl_access",
                    fix_id="password_locked",
                    priority="P0",
                )
            ],
            ctx,
        )

    soup = BeautifulSoup(resp.text, "html.parser")
    ctx.currency = _extract_store_currency_hint(resp.text)
    _extract_theme_and_apps(resp.text, ctx)
    _extract_homepage_entity_signals(soup, ctx)
    ctx.robots_meta_blocked = detect_robots_meta_block(resp, soup)

    items: list[CheckItem] = []
    if ctx.robots_meta_blocked:
        items.append(
            CheckItem(
                "Crawlers",
                "Storefront & WAF Accessibility (/)",
                "FAIL",
                "Homepage has `noindex` or `noai` directive in `X-Robots-Tag` or `<meta name='robots'>`.",
                "Remove `noindex`/`noai` directives so AI search and shopping crawlers can index the storefront.",
                dimension="crawl_access",
                fix_id="robots_blocked",
                priority="P0",
            )
        )
    elif resp.status_code == 200:
        hints = []
        if ctx.currency:
            hints.append(f"currency=`{ctx.currency}`")
        if ctx.theme_name:
            hints.append(f"theme=`{ctx.theme_name}`")
        if ctx.review_apps:
            hints.append(f"reviews=`{', '.join(ctx.review_apps)}`")
        extra = f" ({', '.join(hints)})" if hints else ""
        items.append(
            CheckItem(
                "Crawlers",
                "Storefront & WAF Accessibility (/)",
                "PASS",
                f"HTTP 200 static HTML accessible without WAF challenge{extra}.",
                dimension="crawl_access",
            )
        )
    else:
        items.append(
            CheckItem(
                "Crawlers",
                "Storefront & WAF Accessibility (/)",
                "WARN",
                f"Homepage returned HTTP {resp.status_code}.",
                "Ensure storefront root returns HTTP 200 for standard crawlers.",
                dimension="crawl_access",
                fix_id="waf_blocked",
                priority="P1",
            )
        )

    # Brand Entity & sameAs check
    if ctx.has_org_schema and len(ctx.org_same_as) >= 2:
        items.append(
            CheckItem(
                "Brand Entity",
                "Organization Schema & sameAs (/)",
                "PASS",
                f"`Organization` JSON-LD verified with {len(ctx.org_same_as)} external `sameAs` trust link(s).",
                dimension="decision_trust",
            )
        )
    elif ctx.has_org_schema:
        items.append(
            CheckItem(
                "Brand Entity",
                "Organization Schema & sameAs (/)",
                "WARN",
                f"`Organization` JSON-LD present, but only {len(ctx.org_same_as)} `sameAs` link(s) (found {len(ctx.footer_social_links)} social links in footer).",
                "Add official social/Trustpilot URLs to `Organization.sameAs` so AI agents can verify brand legitimacy.",
                dimension="decision_trust",
                fix_id="brand_entity",
                priority="P1",
            )
        )
    else:
        items.append(
            CheckItem(
                "Brand Entity",
                "Organization Schema & sameAs (/)",
                "WARN",
                f"No `Organization` / `OnlineStore` JSON-LD found on homepage (detected {len(ctx.footer_social_links)} footer social link(s)).",
                "Add `Organization` JSON-LD with `logo`, `contactPoint`, and `sameAs` links on the homepage.",
                dimension="decision_trust",
                fix_id="brand_entity",
                priority="P1",
            )
        )

    return items, ctx


def check_sitemap(session: requests.Session, base_url: str, timeout: int) -> tuple[CheckItem, str]:
    """Check /sitemap.xml and return raw XML text so downstream product discovery can reuse it."""
    url = urljoin(base_url, "/sitemap.xml")
    resp, err = fetch_url(session, url, timeout=timeout, accept="application/xml, text/xml, */*")
    if err or resp is None:
        return (
            CheckItem(
                "Crawlers",
                "Sitemap (/sitemap.xml)",
                "WARN",
                f"Request failed: {err}",
                "Verify `/sitemap.xml` is reachable so AI search engines discover new SKUs quickly.",
                dimension="crawl_access",
                fix_id="sitemap_missing",
                priority="P2",
            ),
            "",
        )
    body = (resp.text or "").strip()
    low = body.lower()
    if resp.status_code == 200 and ("<urlset" in low or "<sitemapindex" in low):
        child_count = low.count("<sitemap>") or low.count("<url>")
        return (
            CheckItem(
                "Crawlers",
                "Sitemap (/sitemap.xml)",
                "PASS",
                f"Valid XML sitemap found ({child_count} entries).",
                dimension="crawl_access",
            ),
            body,
        )
    return (
        CheckItem(
            "Crawlers",
            "Sitemap (/sitemap.xml)",
            "WARN",
            f"HTTP {resp.status_code} or non-XML response on `/sitemap.xml`.",
            "Ensure Shopify's default `/sitemap.xml` is accessible and referenced in `/robots.txt`.",
            dimension="crawl_access",
            fix_id="sitemap_missing",
            priority="P2",
        ),
        "",
    )


def check_protocol_file(
    session: requests.Session,
    base_url: str,
    path: str,
    timeout: int,
    required: bool = True,
) -> CheckItem:
    url = urljoin(base_url, path)
    resp, err = fetch_url(session, url, timeout=timeout, accept="text/markdown, text/plain, */*")
    fix_id = "agents_md" if path == "/agents.md" else "llms_txt"
    priority = "P1" if required else "P2"

    if err or resp is None:
        return CheckItem(
            "Agent Protocol",
            path,
            "FAIL" if required else "WARN",
            f"Request failed: {err}",
            f"Check firewall or theme routing for `{path}`.",
            dimension="crawl_access",
            fix_id=fix_id,
            priority=priority,
        )

    ctype = (resp.headers.get("Content-Type") or "").lower()
    body = resp.text.strip()
    looks_like_html = (
        "text/html" in ctype
        or body.lower().startswith("<!doctype html")
        or body.lower().startswith("<html")
    )

    if resp.status_code == 200 and not looks_like_html and len(body) > 20:
        return CheckItem(
            "Agent Protocol",
            path,
            "PASS",
            f"HTTP 200, Content-Type `{ctype or 'unknown'}`, {len(body.encode('utf-8'))} bytes.",
            dimension="crawl_access",
        )

    if resp.status_code == 200 and looks_like_html:
        return CheckItem(
            "Agent Protocol",
            path,
            "FAIL" if required else "WARN",
            f"HTTP 200 but returned HTML (soft-404 / storefront fallback, Content-Type `{ctype}`).",
            f"Configure a real plain-text/Markdown `{path}` endpoint instead of falling back to storefront HTML.",
            dimension="crawl_access",
            fix_id=fix_id,
            priority=priority,
        )

    return CheckItem(
        "Agent Protocol",
        path,
        "FAIL" if required else "WARN",
        f"HTTP {resp.status_code} (not found or empty).",
        f"Add a machine-readable `{path}` guide summarizing store positioning, shipping/returns, and key product collections."
        if path == "/agents.md"
        else "Optional file; `/agents.md` and product `JSON-LD` carry higher priority.",
        dimension="crawl_access",
        fix_id=fix_id,
        priority=priority,
    )


def _iter_jsonld_objects(data: Any):
    """Yield JSON-LD objects including @graph, lists, and mainEntity wrappers."""
    if isinstance(data, dict):
        if "@graph" in data and isinstance(data["@graph"], list):
            for item in data["@graph"]:
                yield from _iter_jsonld_objects(item)
        else:
            yield data
            main_ent = data.get("mainEntity")
            if isinstance(main_ent, (dict, list)):
                yield from _iter_jsonld_objects(main_ent)
    elif isinstance(data, list):
        for item in data:
            yield from _iter_jsonld_objects(item)


def _node_has_type(node: dict[str, Any], target_types: tuple[str, ...]) -> bool:
    node_type = node.get("@type")
    if isinstance(node_type, str):
        return node_type in target_types
    if isinstance(node_type, list):
        return any(t in target_types for t in node_type)
    return False


def _is_product_node(node: dict[str, Any]) -> bool:
    return _node_has_type(node, ("Product", "ProductGroup"))


def _extract_offers(product_node: dict[str, Any]) -> list[dict[str, Any]]:
    offers = product_node.get("offers")
    collected: list[dict[str, Any]] = []
    if isinstance(offers, dict):
        if isinstance(offers.get("offers"), list):
            collected.extend(o for o in offers["offers"] if isinstance(o, dict))
        collected.append(offers)
    elif isinstance(offers, list):
        collected.extend(o for o in offers if isinstance(o, dict))

    variants = product_node.get("hasVariant")
    if isinstance(variants, list):
        for v in variants:
            if isinstance(v, dict):
                collected.extend(_extract_offers(v))
    return collected


def _select_best_product_node(
    nodes: list[dict[str, Any]], expected_title: str | None = None
) -> dict[str, Any]:
    if len(nodes) == 1:
        return nodes[0]

    norm_expected = re.sub(r"[-_]+", " ", unquote(expected_title or "")).strip().lower()

    def score(node: dict[str, Any]) -> tuple[int, int, int]:
        name = str(node.get("name") or "").strip().lower()
        title_match = 0
        if norm_expected and name:
            if name == norm_expected:
                title_match = 2
            elif norm_expected in name or name in norm_expected:
                title_match = 1
        offers = _extract_offers(node)
        richness = sum(
            1
            for k in ("name", "description", "sku", "brand", "offers", "hasVariant", "aggregateRating")
            if node.get(k)
        )
        return (title_match, len(offers), richness)

    return max(nodes, key=score)


def _extract_rating_from_node(node: dict[str, Any]) -> tuple[bool, float | None, int | None]:
    agg = node.get("aggregateRating")
    if isinstance(agg, dict):
        rv_raw = agg.get("ratingValue")
        rc_raw = agg.get("reviewCount") or agg.get("ratingCount")
        rv = None
        rc = None
        try:
            if rv_raw is not None and str(rv_raw).strip():
                rv = float(str(rv_raw).strip())
        except ValueError:
            rv = None
        try:
            if rc_raw is not None and str(rc_raw).strip():
                rc = int(float(str(rc_raw).strip()))
        except ValueError:
            rc = None
        if rv is not None or rc is not None:
            return True, rv, rc

    reviews = node.get("review")
    if isinstance(reviews, list) and len(reviews) > 0:
        return True, None, len(reviews)
    if isinstance(reviews, dict):
        return True, None, 1
    return False, None, None


def parse_product_jsonld(
    html: str, expected_title: str | None = None
) -> tuple[bool, dict[str, bool], list[str]]:
    """Backward-compatible wrapper returning (found, fields, prices)."""
    found, fields, prices, _meta = parse_product_jsonld_extended(html, expected_title=expected_title)
    return found, fields, prices


def parse_product_jsonld_extended(
    html: str,
    expected_title: str | None = None,
    soup: BeautifulSoup | None = None,
) -> tuple[bool, dict[str, bool], list[str], dict[str, Any]]:
    page_soup = soup or BeautifulSoup(html, "html.parser")
    scripts = page_soup.find_all("script", attrs={"type": re.compile(r"application/ld\+json", re.I)})

    product_nodes: list[dict[str, Any]] = []
    has_faq_schema = False
    broken_blocks = 0

    for script in scripts:
        raw = (script.string or script.get_text() or "").strip()
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            broken_blocks += 1
            continue
        for obj in _iter_jsonld_objects(parsed):
            if _is_product_node(obj):
                product_nodes.append(obj)
            if _node_has_type(obj, ("FAQPage",)):
                has_faq_schema = True

    meta: dict[str, Any] = {
        "currencies": [],
        "has_faq_schema": has_faq_schema,
        "has_reviews": False,
        "rating_value": None,
        "review_count": None,
        "broken_blocks": broken_blocks,
        "product_name": "",
        "brand_name": "",
        "availability": "",
        "offer_count": 0,
    }

    if not product_nodes:
        return False, {}, [], meta

    node = _select_best_product_node(product_nodes, expected_title=expected_title)
    offers = _extract_offers(node)
    variants = node.get("hasVariant") if isinstance(node.get("hasVariant"), list) else []

    meta["product_name"] = str(node.get("name") or "").strip()
    meta["offer_count"] = len(offers)

    has_gtin = any(bool(node.get(k)) for k in GTIN_KEYS)
    has_sku = bool(node.get("sku"))
    brand_val = node.get("brand")
    if isinstance(brand_val, str) and brand_val.strip():
        meta["brand_name"] = brand_val.strip()
    elif isinstance(brand_val, dict) and str(brand_val.get("name") or "").strip():
        meta["brand_name"] = str(brand_val.get("name")).strip()
    has_brand = bool(meta["brand_name"])

    has_reviews, rating_value, review_count = _extract_rating_from_node(node)
    meta["has_reviews"] = has_reviews
    meta["rating_value"] = rating_value
    meta["review_count"] = review_count

    for v in variants:
        if isinstance(v, dict):
            if v.get("sku"):
                has_sku = True
            if any(bool(v.get(k)) for k in GTIN_KEYS):
                has_gtin = True

    jsonld_prices: list[str] = []
    jsonld_currencies: list[str] = []
    has_price = False
    has_currency = False
    has_availability = False
    has_shipping = bool(node.get("shippingDetails"))
    has_return = bool(node.get("hasMerchantReturnPolicy"))

    for offer in offers:
        if offer.get("sku"):
            has_sku = True
        if any(bool(offer.get(k)) for k in GTIN_KEYS):
            has_gtin = True
        for price_key in ("price", "lowPrice", "highPrice"):
            price_val = offer.get(price_key)
            if price_val is not None and str(price_val).strip() != "":
                has_price = True
                p_str = str(price_val).strip()
                if p_str not in jsonld_prices:
                    jsonld_prices.append(p_str)
        curr = offer.get("priceCurrency")
        if curr and str(curr).strip():
            has_currency = True
            c_str = str(curr).strip().upper()
            if c_str not in jsonld_currencies:
                jsonld_currencies.append(c_str)
        avail = offer.get("availability")
        if avail:
            has_availability = True
            if not meta["availability"]:
                meta["availability"] = str(avail).split("/")[-1]
        if offer.get("shippingDetails"):
            has_shipping = True
        if offer.get("hasMerchantReturnPolicy"):
            has_return = True

    meta["currencies"] = jsonld_currencies

    fields = {
        "name": bool(meta["product_name"]),
        "description": bool(node.get("description")),
        "brand": has_brand,
        "sku": has_sku,
        "gtin/barcode": has_gtin,
        "price": has_price,
        "priceCurrency": has_currency,
        "availability": has_availability,
        "shippingDetails": has_shipping,
        "hasMerchantReturnPolicy": has_return,
        "aggregateRating": has_reviews,
    }
    return True, fields, jsonld_prices, meta


def _count_words(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fff]", text))


def _is_spec_details(details_tag: Any) -> bool:
    """Distinguish real product spec <details> blocks from Dawn theme Shipping/Returns accordions."""
    summary = details_tag.find("summary")
    summary_text = summary.get_text(" ", strip=True) if summary else ""
    if summary_text and NON_SPEC_SUMMARY_PATTERN.search(summary_text) and not SPEC_KEYWORD_PATTERN.search(summary_text):
        return False
    inner_text = details_tag.get_text(" ", strip=True)
    return bool(details_tag.find("table") or SPEC_KEYWORD_PATTERN.search(inner_text))


def _analyze_images(container: BeautifulSoup) -> tuple[int, int, list[str], list[str]]:
    """Count meaningful content images, missing alt count/samples, and spec-in-image traps."""
    imgs = container.find_all("img")
    valid_imgs = 0
    missing_alt = 0
    missing_alt_samples: list[str] = []
    spec_traps: list[str] = []

    for img in imgs:
        if str(img.get("aria-hidden") or "").lower() == "true" or str(img.get("role") or "").lower() == "presentation":
            continue
        width = str(img.get("width") or "").strip()
        height = str(img.get("height") or "").strip()
        if width in ("1", "0") or height in ("1", "0"):
            continue
        src = str(img.get("src") or img.get("data-src") or "").strip()
        src_low = src.lower()
        if any(tok in src_low for tok in ("pixel", "spacer", "blank.gif", "data:image/svg")):
            continue
        valid_imgs += 1
        fname = urlparse(src).path.rstrip("/").split("/")[-1] if src else "inline-img"
        alt = str(img.get("alt") or "").strip()

        if len(alt) < 3:
            missing_alt += 1
            if fname and fname not in missing_alt_samples and len(missing_alt_samples) < 5:
                missing_alt_samples.append(fname[:48])

        if SPEC_IMAGE_TRAP_PATTERN.search(fname) or SPEC_IMAGE_TRAP_PATTERN.search(alt):
            label = fname[:48] or alt[:40]
            if label and label not in spec_traps and len(spec_traps) < 5:
                spec_traps.append(label)

    return valid_imgs, missing_alt, missing_alt_samples, spec_traps


def analyze_content_structure(
    html: str, catalog_body_html: str | None = None
) -> tuple[int, int, bool, bool, bool]:
    """Backward-compatible wrapper returning (word_count, img_count, has_table, has_details, image_heavy)."""
    res = analyze_content_structure_extended(html, catalog_body_html=catalog_body_html)
    return (
        res["word_count"],
        res["image_count"],
        res["has_table"],
        res["has_details"],
        res["image_heavy"],
    )


def analyze_content_structure_extended(
    html: str,
    catalog_body_html: str | None = None,
    has_faq_schema: bool = False,
    soup: BeautifulSoup | None = None,
) -> dict[str, Any]:
    """Deep content readability analysis with single-pass DOM reuse and false-positive filtering."""
    page_soup = soup or BeautifulSoup(html, "html.parser")
    main_el = page_soup.find("main") or page_soup.body or page_soup

    has_table = bool(main_el.find("table"))
    has_spec_details = any(_is_spec_details(d) for d in main_el.find_all("details"))

    # Extract text from <main> without re-parsing entire HTML
    main_text_parts = []
    for node in main_el.descendants:
        if isinstance(node, str):
            parent = getattr(node, "parent", None)
            if parent and parent.name in ("script", "style", "noscript", "svg", "template"):
                continue
            stripped = node.strip()
            if stripped:
                main_text_parts.append(stripped)
    main_text = " ".join(main_text_parts)
    main_word_count = _count_words(main_text)
    main_img_count, main_missing_alt, main_alt_samples, main_traps = _analyze_images(main_el)

    body_word_count = 0
    body_img_count = 0
    body_missing_alt = 0
    body_alt_samples: list[str] = []
    body_traps: list[str] = []
    body_text = ""

    if catalog_body_html and catalog_body_html.strip():
        desc_soup = BeautifulSoup(catalog_body_html, "html.parser")
        has_table = has_table or bool(desc_soup.find("table"))
        has_spec_details = has_spec_details or any(_is_spec_details(d) for d in desc_soup.find_all("details"))
        body_text = desc_soup.get_text(separator=" ", strip=True)
        body_word_count = _count_words(body_text)
        body_img_count, body_missing_alt, body_alt_samples, body_traps = _analyze_images(desc_soup)

    combined_text = f"{body_text} {main_text}".strip()
    has_spec_keywords = bool(SPEC_KEYWORD_PATTERN.search(combined_text))
    spec_traps = list(dict.fromkeys(body_traps + main_traps))[:5]

    if catalog_body_html and catalog_body_html.strip():
        word_count = body_word_count
        if body_img_count > 0:
            img_count = body_img_count
            missing_alt_count = body_missing_alt
            missing_alt_samples = body_alt_samples
        else:
            img_count = main_img_count
            missing_alt_count = main_missing_alt
            missing_alt_samples = main_alt_samples
        theme_has_rich_specs = main_word_count >= 180 and (has_table or has_spec_details or has_spec_keywords)
        image_heavy = (
            (body_word_count < 120 and body_img_count >= 5)
            or (body_word_count < 80 and not has_table and not has_spec_details and not theme_has_rich_specs)
            or (len(spec_traps) > 0 and not has_table and not has_spec_details)
        )
    else:
        word_count = main_word_count
        img_count = main_img_count
        missing_alt_count = main_missing_alt
        missing_alt_samples = main_alt_samples
        image_heavy = (
            (main_word_count < 120 and main_img_count >= 5)
            or (main_word_count < 80 and not has_table and not has_spec_details)
            or (len(spec_traps) > 0 and not has_table and not has_spec_details)
        )

    has_faq = has_faq_schema
    if not has_faq:
        for el in main_el.find_all(["h1", "h2", "h3", "h4", "summary"]):
            if FAQ_HEADING_PATTERN.search(el.get_text(" ", strip=True)):
                has_faq = True
                break

    canonical_el = page_soup.find(
        "link",
        rel=lambda v: v and "canonical" in [x.lower() for x in (v if isinstance(v, list) else [v])],
    )
    has_canonical = bool(canonical_el and canonical_el.get("href"))

    og_title = page_soup.find("meta", property="og:title")
    og_desc = page_soup.find("meta", property="og:description")
    og_img = page_soup.find("meta", property="og:image")
    has_og_meta = bool(
        og_title and og_title.get("content")
        and og_desc and og_desc.get("content")
        and og_img and og_img.get("content")
    )

    meta_desc_el = page_soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)})
    meta_desc_text = str(meta_desc_el.get("content") or "").strip() if meta_desc_el else ""
    meta_desc_ok = len(meta_desc_text) >= 40

    static_review_hint = bool(
        re.search(r"\b\d+(?:\.\d)?\s*(?:out of 5|/\s*5\s*stars?)\b|\(\d+\s*reviews?\)", main_text, re.I)
    )
    h1_el = page_soup.find("h1")
    h1_title = h1_el.get_text(" ", strip=True) if h1_el else ""

    return {
        "word_count": word_count,
        "body_word_count": body_word_count,
        "main_word_count": main_word_count,
        "image_count": img_count,
        "missing_alt_count": missing_alt_count,
        "missing_alt_samples": missing_alt_samples,
        "spec_image_traps": spec_traps,
        "has_table": has_table,
        "has_details": has_spec_details,
        "has_spec_keywords": has_spec_keywords,
        "has_faq": has_faq,
        "image_heavy": image_heavy,
        "has_canonical": has_canonical,
        "has_og_meta": has_og_meta,
        "meta_desc_ok": meta_desc_ok,
        "static_review_hint": static_review_hint,
        "h1_title": h1_title,
    }


def parse_price_float(raw: str | None) -> float | None:
    """Parse US (`1,299.50`) and European (`1.299,50` / `199,00` / `1.299`) price strings."""
    if raw is None:
        return None
    cleaned = re.sub(r"[^0-9.,]", "", str(raw).strip())
    if not cleaned:
        return None

    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        parts = cleaned.split(",")
        if len(parts) == 2 and len(parts[1]) in (1, 2):
            cleaned = parts[0] + "." + parts[1]
        else:
            cleaned = cleaned.replace(",", "")
    elif cleaned.count(".") >= 2:
        cleaned = cleaned.replace(".", "")

    try:
        return float(cleaned)
    except ValueError:
        return None


def prices_mismatch(catalog_prices: list[str], jsonld_prices: list[str]) -> bool:
    cat_vals = [v for p in catalog_prices if (v := parse_price_float(p)) is not None]
    jld_vals = [v for p in jsonld_prices if (v := parse_price_float(p)) is not None]
    if not cat_vals or not jld_vals:
        return False
    for cv in cat_vals:
        for jv in jld_vals:
            if abs(cv - jv) <= 0.01:
                return False
    return True


def _check_variant_naming(variants: list[dict[str, Any]]) -> bool:
    if len(variants) <= 1:
        return False
    bad_titles = 0
    for v in variants:
        if not isinstance(v, dict):
            continue
        title = str(v.get("title") or "").strip().lower()
        if not title or title in ("default title", "option 1", "option 2", "variant") or re.fullmatch(r"\d{4,}", title):
            bad_titles += 1
    return bad_titles > 0


def _check_variant_image_mapping(variants: list[dict[str, Any]]) -> bool | None:
    """Return True if multi-variant products map distinct images to variants (important for Meta Muse)."""
    if len(variants) <= 1:
        return None
    mapped = sum(
        1
        for v in variants
        if isinstance(v, dict) and (v.get("featured_image") or v.get("image_id"))
    )
    return mapped >= max(1, len(variants) // 2)


def _discover_products_from_sitemap(
    session: requests.Session,
    base_url: str,
    limit: int,
    timeout: int,
    sitemap_xml: str = "",
) -> list[str]:
    """Fallback product URL discovery via cached or fetched /sitemap.xml -> sitemap_products_*.xml."""
    if limit <= 0:
        return []
    xml_text = sitemap_xml
    if not xml_text:
        sitemap_url = urljoin(base_url, "/sitemap.xml")
        resp, err = fetch_url(session, sitemap_url, timeout=timeout, accept="application/xml, text/xml, */*")
        if err or resp is None or resp.status_code != 200:
            return []
        xml_text = resp.text or ""

    locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml_text, flags=re.I)
    product_urls: list[str] = []
    product_sitemaps = [u for u in locs if "sitemap_products" in u.lower()]

    if product_sitemaps:
        for sm_url in product_sitemaps[:2]:
            sm_resp, sm_err = fetch_url(session, sm_url, timeout=timeout, accept="application/xml, text/xml, */*")
            if sm_err or sm_resp is None or sm_resp.status_code != 200:
                continue
            sub_locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", sm_resp.text or "", flags=re.I)
            for u in sub_locs:
                if "/products/" in urlparse(u).path.lower() and u not in product_urls:
                    product_urls.append(u)
                    if len(product_urls) >= limit:
                        return product_urls
    else:
        for u in locs:
            if "/products/" in urlparse(u).path.lower() and u not in product_urls:
                product_urls.append(u)
                if len(product_urls) >= limit:
                    return product_urls

    return product_urls


def _enrich_product_via_single_json(
    session: requests.Session, entry: dict[str, Any], timeout: int
) -> None:
    """When /products.json failed, try single-product `/products/<handle>.json` for body_html & variants."""
    if entry.get("body_html") is not None:
        return
    url = entry.get("url") or ""
    parsed = urlparse(url)
    if "/products/" not in parsed.path.lower():
        return
    json_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path.rstrip('/')}.json"
    resp, err = fetch_url(session, json_url, timeout=min(timeout, 8), accept="application/json")
    if err or resp is None or resp.status_code != 200:
        return
    try:
        payload = resp.json()
    except ValueError:
        return
    prod = payload.get("product") if isinstance(payload, dict) else None
    if not isinstance(prod, dict):
        return
    variants = prod.get("variants") if isinstance(prod.get("variants"), list) else []
    entry["title"] = prod.get("title") or entry["title"]
    entry["body_html"] = prod.get("body_html") or ""
    entry["product_type"] = str(prod.get("product_type") or "").strip()
    entry["variant_count"] = len(variants)
    entry["variant_image_mapped"] = _check_variant_image_mapping(variants)
    entry["prices"] = [
        str(v.get("price")) for v in variants if isinstance(v, dict) and v.get("price") is not None
    ]
    entry["sku_present"] = any(isinstance(v, dict) and bool(v.get("sku")) for v in variants)
    entry["barcode_present"] = any(isinstance(v, dict) and bool(v.get("barcode")) for v in variants)
    entry["variant_naming_issue"] = _check_variant_naming(variants)


def discover_products(
    session: requests.Session,
    base_url: str,
    limit: int,
    explicit_urls: list[str],
    timeout: int,
    store_currency: str | None = None,
    sitemap_xml: str = "",
) -> tuple[CheckItem, list[dict[str, Any]]]:
    products: list[dict[str, Any]] = []

    if limit <= 0:
        catalog_check = CheckItem(
            "Catalog",
            "/products.json",
            "SKIP",
            "Skipped `/products.json` sampling (`--products 0`).",
            dimension="structured_data",
        )
    else:
        catalog_url = urljoin(base_url, f"/products.json?limit={limit}")
        resp, err = fetch_url(session, catalog_url, timeout=timeout, accept="application/json")

        if err or resp is None:
            catalog_check = CheckItem(
                "Catalog",
                "/products.json",
                "WARN",
                f"Could not fetch `/products.json`: {err}",
                "If `/products.json` is intentionally restricted, pass `--product-url` to audit specific product pages.",
                dimension="structured_data",
                fix_id="catalog_feed",
                priority="P1",
            )
        elif resp.status_code != 200:
            waf_hit, waf_reason = detect_waf_block(resp)
            detail = (
                f"Blocked on `/products.json`: {waf_reason}."
                if waf_hit
                else f"HTTP {resp.status_code} on `/products.json` (disabled or non-Shopify endpoint)."
            )
            catalog_check = CheckItem(
                "Catalog",
                "/products.json",
                "WARN",
                detail,
                "Pass `--product-url` directly to inspect specific product pages.",
                dimension="structured_data",
                fix_id="waf_blocked" if waf_hit else "catalog_feed",
                priority="P1",
            )
        else:
            raw_products: list[Any] = []
            try:
                payload = resp.json()
                if isinstance(payload, dict) and isinstance(payload.get("products"), list):
                    raw_products = payload["products"]
            except ValueError:
                raw_products = []

            if not raw_products:
                catalog_check = CheckItem(
                    "Catalog",
                    "/products.json",
                    "WARN",
                    "HTTP 200 on `/products.json`, but returned no valid `products` list.",
                    dimension="structured_data",
                    fix_id="catalog_feed",
                    priority="P1",
                )
            else:
                missing_sku = 0
                missing_barcode = 0
                for item in raw_products[:limit]:
                    if not isinstance(item, dict):
                        continue
                    variants = item.get("variants") if isinstance(item.get("variants"), list) else []
                    variant_prices = [
                        str(v.get("price"))
                        for v in variants
                        if isinstance(v, dict) and v.get("price") is not None
                    ]
                    sku_ok = any(isinstance(v, dict) and bool(v.get("sku")) for v in variants)
                    barcode_ok = any(isinstance(v, dict) and bool(v.get("barcode")) for v in variants)
                    if not sku_ok:
                        missing_sku += 1
                    if not barcode_ok:
                        missing_barcode += 1
                    handle = item.get("handle", "")
                    products.append(
                        {
                            "title": item.get("title") or handle or "Untitled Product",
                            "url": urljoin(base_url, f"/products/{handle}") if handle else "",
                            "prices": variant_prices,
                            "currency": store_currency,
                            "product_type": str(item.get("product_type") or "").strip(),
                            "variant_count": len(variants),
                            "variant_image_mapped": _check_variant_image_mapping(variants),
                            "sku_present": sku_ok,
                            "barcode_present": barcode_ok,
                            "variant_naming_issue": _check_variant_naming(variants),
                            "body_html": item.get("body_html") or "",
                        }
                    )

                if not products:
                    catalog_check = CheckItem(
                        "Catalog",
                        "/products.json",
                        "WARN",
                        "No valid product entries parsed from `/products.json`.",
                        dimension="structured_data",
                        fix_id="catalog_feed",
                        priority="P1",
                    )
                else:
                    status = "PASS" if (missing_sku == 0 and missing_barcode == 0) else "WARN"
                    catalog_check = CheckItem(
                        "Catalog",
                        "/products.json",
                        status,
                        f"Sampled {len(products)} products; missing SKU on {missing_sku}/{len(products)}, missing Barcode/GTIN on {missing_barcode}/{len(products)}.",
                        ""
                        if status == "PASS"
                        else "Populate Shopify variant SKU and Barcode (GTIN/UPC/EAN) fields so catalogs and AI feeds can match exact models.",
                        dimension="structured_data",
                        fix_id="" if status == "PASS" else "missing_gtin",
                        priority="P1",
                    )

    if limit > 0 and not products:
        sitemap_prods = _discover_products_from_sitemap(
            session, base_url, limit=limit, timeout=timeout, sitemap_xml=sitemap_xml
        )
        if sitemap_prods:
            catalog_check.detail += f" Fallback discovered {len(sitemap_prods)} product URL(s) from `/sitemap.xml`."
            for p_url in sitemap_prods:
                slug = unquote(urlparse(p_url).path.rstrip("/").split("/")[-1] or p_url)
                products.append(
                    {
                        "title": slug,
                        "url": p_url,
                        "prices": [],
                        "currency": store_currency,
                        "variant_count": None,
                        "sku_present": None,
                        "barcode_present": None,
                        "variant_naming_issue": False,
                        "body_html": None,
                    }
                )

    seen_urls = {p["url"] for p in products if p.get("url")}
    for extra in explicit_urls:
        full_url = extra if re.match(r"^https?://", extra, re.I) else urljoin(base_url, extra)
        if full_url not in seen_urls:
            slug = unquote(urlparse(full_url).path.rstrip("/").split("/")[-1] or full_url)
            products.append(
                {
                    "title": slug,
                    "url": full_url,
                    "prices": [],
                    "currency": store_currency,
                    "variant_count": None,
                    "sku_present": None,
                    "barcode_present": None,
                    "variant_naming_issue": False,
                    "body_html": None,
                }
            )
            seen_urls.add(full_url)

    return catalog_check, products


def _audit_single_product(
    session: requests.Session,
    entry: dict[str, Any],
    timeout: int,
    site_ctx: SiteContext | None = None,
) -> ProductAudit | None:
    url = entry.get("url")
    if not url:
        return None

    # Best-effort single-product .json enrichment when /products.json wasn't available
    if entry.get("body_html") is None and isinstance(session, requests.Session):
        _enrich_product_via_single_json(session, entry, timeout=timeout)

    raw_handle = urlparse(url).path.rstrip("/").split("/")[-1]
    dirty_handle = bool("%" in raw_handle or re.search(r"[^\x00-\x7F]", unquote(raw_handle)))

    pa = ProductAudit(
        title=entry["title"],
        url=url,
        dirty_url_handle=dirty_handle,
        catalog_prices=list(entry.get("prices") or []),
        catalog_currency=entry.get("currency"),
        catalog_product_type=str(entry.get("product_type") or "").strip(),
        catalog_variant_count=entry.get("variant_count"),
        variant_image_mapped=entry.get("variant_image_mapped"),
        catalog_sku_present=entry.get("sku_present"),
        catalog_barcode_present=entry.get("barcode_present"),
        variant_naming_issue=bool(entry.get("variant_naming_issue", False)),
    )
    resp, err = fetch_url(session, url, timeout=timeout)
    if err or resp is None:
        pa.notes.append(f"HTTP fetch failed: {err}")
        return pa

    pa.http_status = resp.status_code
    waf_hit, waf_reason = detect_waf_block(resp)
    if waf_hit:
        pa.waf_blocked = True
        pa.notes.append(f"WAF blocked product page: {waf_reason}.")
        return pa

    if resp.status_code != 200:
        pa.notes.append(f"Unexpected HTTP {resp.status_code} on product page.")
        return pa

    # Single-pass BeautifulSoup parse shared across JSON-LD, robots meta, and content analysis
    soup = BeautifulSoup(resp.text, "html.parser")
    if site_ctx is not None:
        _extract_theme_and_apps(resp.text, site_ctx)
    pa.robots_blocked_meta = detect_robots_meta_block(resp, soup)

    page_currency = _extract_store_currency_hint(resp.text) or pa.catalog_currency
    found, fields, jprices, jmeta = parse_product_jsonld_extended(
        resp.text, expected_title=pa.title, soup=soup
    )
    pa.jsonld_found = found
    pa.jsonld_broken_blocks = int(jmeta.get("broken_blocks") or 0)
    pa.jsonld_offer_count = int(jmeta.get("offer_count") or 0)
    pa.jsonld_fields = fields
    pa.jsonld_brand = str(jmeta.get("brand_name") or "")
    pa.jsonld_prices = jprices
    pa.jsonld_currencies = list(jmeta.get("currencies") or [])
    pa.jsonld_availability = str(jmeta.get("availability") or "")

    raw_mismatch = prices_mismatch(pa.catalog_prices, pa.jsonld_prices)
    if raw_mismatch and page_currency and pa.jsonld_currencies and page_currency not in pa.jsonld_currencies:
        pa.currency_mismatch_suspected = True
        pa.price_mismatch = False
        pa.notes.append(
            f"Multi-currency difference detected (store={page_currency}, JSON-LD={pa.jsonld_currencies})."
        )
    else:
        pa.price_mismatch = raw_mismatch

    content = analyze_content_structure_extended(
        resp.text,
        catalog_body_html=entry.get("body_html"),
        has_faq_schema=bool(jmeta.get("has_faq_schema")),
        soup=soup,
    )

    # Backfill clean human-readable title from JSON-LD name or <h1> when title came from URL slug
    real_title = jmeta.get("product_name") or content.get("h1_title") or ""
    if real_title and (pa.title == unquote(raw_handle) or "%" in pa.title or "-" in pa.title and " " not in pa.title):
        pa.title = real_title

    # Meta Muse shopping-strategy heuristics:
    # 1) Clear descriptive title (avoid vague 1-word codenames or >140 char keyword stuffing)
    title_words = re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fff]+", pa.title)
    pa.muse_title_clear = (len(title_words) >= 2) and (len(pa.title) <= 140)

    # 2) Key specs / materials / sizing present within the top 6,000 chars (Meta Catalog limit)
    top6k_text = ""
    if entry.get("body_html"):
        top6k_text = BeautifulSoup(str(entry["body_html"]), "html.parser").get_text(" ", strip=True)[:6000]
    else:
        top6k_text = BeautifulSoup(resp.text, "html.parser").get_text(" ", strip=True)[:6000]
    pa.muse_top6k_specs_ok = (len(top6k_text) >= 120) and bool(
        SPEC_KEYWORD_PATTERN.search(top6k_text) or content["has_table"] or content["has_details"]
    )

    pa.word_count = content["word_count"]
    pa.body_word_count = content["body_word_count"]
    pa.main_word_count = content["main_word_count"]
    pa.image_count = content["image_count"]
    pa.missing_alt_count = content["missing_alt_count"]
    pa.missing_alt_samples = list(content.get("missing_alt_samples") or [])
    pa.spec_image_traps = list(content.get("spec_image_traps") or [])
    pa.has_table = content["has_table"]
    pa.has_details = content["has_details"]
    pa.has_spec_keywords = content["has_spec_keywords"]
    pa.has_faq = content["has_faq"]
    pa.image_heavy_flag = content["image_heavy"]
    pa.has_canonical = content["has_canonical"]
    pa.has_og_meta = content["has_og_meta"]
    pa.meta_desc_ok = content["meta_desc_ok"]

    pa.has_static_reviews = bool(jmeta.get("has_reviews") or content["static_review_hint"])
    pa.rating_value = jmeta.get("rating_value")
    pa.review_count = jmeta.get("review_count")

    if pa.robots_blocked_meta:
        pa.notes.append("Product page contains `noindex` / `noai` directive.")
    if pa.jsonld_broken_blocks > 0:
        pa.notes.append(f"Found {pa.jsonld_broken_blocks} malformed JSON-LD script block(s).")
    if not found:
        pa.notes.append("No `Product` JSON-LD block found in initial HTML.")
    if pa.price_mismatch:
        pa.notes.append(
            f"Price mismatch: `/products.json`={pa.catalog_prices} vs `JSON-LD`={pa.jsonld_prices}."
        )
    if pa.image_heavy_flag:
        pa.notes.append(
            f"Image-heavy / thin text ({pa.word_count} words, {pa.image_count} images, table={pa.has_table}, spec_details={pa.has_details})."
        )
    if pa.spec_image_traps:
        pa.notes.append(f"Potential specs trapped in images: {', '.join(pa.spec_image_traps)}.")
    if pa.dirty_url_handle:
        pa.notes.append(f"Non-ASCII / encoded characters in URL handle (`{raw_handle}`).")
    return pa


def audit_products(
    session: requests.Session,
    product_entries: list[dict[str, Any]],
    timeout: int,
    concurrency: int = 4,
    site_ctx: SiteContext | None = None,
) -> list[ProductAudit]:
    if not product_entries:
        return []
    workers = max(1, min(concurrency, len(product_entries)))
    if workers == 1 or not isinstance(session, requests.Session):
        out = []
        for entry in product_entries:
            pa = _audit_single_product(session, entry, timeout=timeout, site_ctx=site_ctx)
            if pa is not None:
                out.append(pa)
        return out

    results_by_idx: dict[int, ProductAudit] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        fut_map = {
            pool.submit(_audit_single_product, session, entry, timeout, site_ctx): idx
            for idx, entry in enumerate(product_entries)
        }
        for fut in as_completed(fut_map):
            idx = fut_map[fut]
            pa = fut.result()
            if pa is not None:
                results_by_idx[idx] = pa
    return [results_by_idx[i] for i in sorted(results_by_idx)]


def _extract_policy_body_text(resp: requests.Response) -> tuple[bool, str, str]:
    """Validate policy response (incl. WAF, password, soft-404) and return (ok, reason, body_text)."""
    if resp is None:
        return False, "ERR", ""
    waf_hit, waf_reason = detect_waf_block(resp)
    if waf_hit:
        return False, waf_reason, ""
    if resp.status_code != 200:
        return False, str(resp.status_code), ""

    final_url = str(getattr(resp, "url", "") or "")
    if "/password" in urlparse(final_url).path.lower():
        return False, "password-protected", ""

    soup = BeautifulSoup(resp.text, "html.parser")
    policy_body = soup.select_one(".shopify-policy__body")
    if policy_body:
        body_text = policy_body.get_text(separator=" ", strip=True)
        if len(body_text) >= 40:
            return True, "200", body_text

    title_text = (soup.title.get_text(strip=True) if soup.title else "").lower()
    h1_text = (soup.find("h1").get_text(strip=True) if soup.find("h1") else "").lower()
    if any(tok in title_text or tok in h1_text for tok in ("404", "not found", "page not found")):
        return False, "soft-404", ""

    main_el = soup.find("main") or soup.body or soup
    plain_text = main_el.get_text(separator=" ", strip=True)
    if len(plain_text) < 120:
        return False, "empty", ""

    return True, "200", plain_text


def _is_valid_policy_response(resp: requests.Response | None) -> tuple[bool, str]:
    if resp is None:
        return False, "ERR"
    ok, reason, _body = _extract_policy_body_text(resp)
    return ok, reason


def check_policies(
    session: requests.Session,
    base_url: str,
    timeout: int,
    site_ctx: SiteContext | None = None,
) -> list[CheckItem]:
    missing = []
    present = []
    vague_policies = []

    def _fetch_one(label: str, path: str):
        url = urljoin(base_url, path)
        resp, err = fetch_url(session, url, timeout=timeout)
        return label, path, resp, err

    rows = []
    if isinstance(session, requests.Session):
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(_fetch_one, lb, pt) for lb, pt in POLICY_PATHS.items()]
            for fut in futs:
                rows.append(fut.result())
    else:
        for lb, pt in POLICY_PATHS.items():
            rows.append(_fetch_one(lb, pt))

    for label, path, resp, err in rows:
        if err is not None:
            missing.append(f"{label} ({path} -> ERR)")
            continue
        ok, reason, body_text = _extract_policy_body_text(resp)
        if ok:
            present.append(label)
            if label in ("Shipping Policy", "Refund Policy"):
                m_num = POLICY_NUMBER_PATTERN.search(body_text)
                if not m_num:
                    vague_policies.append(label)
                elif site_ctx is not None:
                    if label == "Refund Policy":
                        dm = RETURN_DAYS_PATTERN.search(body_text)
                        if dm:
                            day_str = next((g for g in dm.groups() if g), None)
                            if day_str:
                                site_ctx.return_days_extracted = int(day_str)
                    elif label == "Shipping Policy" and not site_ctx.shipping_snippet:
                        site_ctx.shipping_snippet = m_num.group(0).strip()
        else:
            missing.append(f"{label} ({path} -> {reason})")

    if not missing and not vague_policies:
        extra = ""
        if site_ctx and site_ctx.return_days_extracted:
            extra = f" Extracted return window: {site_ctx.return_days_extracted} days."
        return [
            CheckItem(
                "Trust & Policies",
                "Standard Shopify Policy Pages",
                "PASS",
                f"All 4 standard policy endpoints verified with concrete timelines/terms ({', '.join(present)}).{extra}",
                dimension="decision_trust",
            )
        ]

    if not missing and vague_policies:
        return [
            CheckItem(
                "Trust & Policies",
                "Standard Shopify Policy Pages",
                "WARN",
                f"All 4 pages exist, but {', '.join(vague_policies)} body text lacks explicit timeframes (e.g. '30 days', '3-5 business days').",
                "State concrete delivery windows, free-shipping thresholds, and return windows in plain text.",
                dimension="decision_trust",
                fix_id="policy_pages",
                priority="P1",
            )
        ]

    return [
        CheckItem(
            "Trust & Policies",
            "Standard Shopify Policy Pages",
            "WARN" if len(present) >= 2 else "FAIL",
            f"Present: {len(present)}/4. Missing or invalid: " + "; ".join(missing),
            "Publish Shipping, Refund, Privacy, and Terms policies under Shopify Settings > Policies so agents and Merchant Center can verify them.",
            dimension="decision_trust",
            fix_id="policy_pages",
            priority="P1" if len(present) >= 2 else "P0",
        )
    ]


def compute_scorecard(
    checks: list[CheckItem], product_audits: list[ProductAudit]
) -> AuditScorecard:
    """Compute a 100-point rubric across 5 AI-readiness dimensions."""
    check_map = {c.name: c for c in checks}

    # --- 1. Crawl & Access (20 pts) ---
    crawl_score = 0
    robots_c = check_map.get("AI Bot Access (/robots.txt)")
    if robots_c and robots_c.status == "PASS":
        crawl_score += 8
    elif robots_c and robots_c.status == "WARN":
        crawl_score += 4

    waf_c = check_map.get("Storefront & WAF Accessibility (/)")
    if waf_c and waf_c.status == "PASS":
        crawl_score += 4
    elif waf_c and waf_c.status == "WARN":
        crawl_score += 2
    elif waf_c is None:
        crawl_score += 4

    sitemap_c = check_map.get("Sitemap (/sitemap.xml)")
    if sitemap_c and sitemap_c.status == "PASS":
        crawl_score += 3
    elif sitemap_c is None:
        crawl_score += 2

    agents_c = check_map.get("/agents.md")
    if agents_c and agents_c.status == "PASS":
        crawl_score += 3

    llms_c = check_map.get("/llms.txt")
    if llms_c and llms_c.status == "PASS":
        crawl_score += 2

    # --- 2. Structured Product Data (25 pts) ---
    struct_score = 0
    cat_c = check_map.get("/products.json")
    if cat_c:
        if cat_c.status == "PASS":
            struct_score += 6
        elif cat_c.status == "SKIP":
            struct_score += 3
        elif cat_c.status == "WARN" and "Sampled" in cat_c.detail:
            struct_score += 3

    valid_prods = [p for p in product_audits if p.http_status == 200 and not p.waf_blocked]
    if valid_prods:
        key_schema = (
            "name",
            "description",
            "brand",
            "sku",
            "gtin/barcode",
            "price",
            "priceCurrency",
            "availability",
            "shippingDetails",
            "hasMerchantReturnPolicy",
        )
        schema_ratios = []
        for p in valid_prods:
            if not p.jsonld_found:
                schema_ratios.append(0.0)
            else:
                present_n = sum(1 for k in key_schema if p.jsonld_fields.get(k, False))
                schema_ratios.append(present_n / len(key_schema))
        avg_schema = sum(schema_ratios) / len(schema_ratios)
        struct_score += round(avg_schema * 14)

        mismatch_n = sum(1 for p in valid_prods if p.price_mismatch)
        if mismatch_n == 0:
            struct_score += 5
        elif mismatch_n < len(valid_prods):
            struct_score += 2

    # --- 3. Content Readability & Infographic Trap (25 pts) ---
    content_score = 0
    if valid_prods:
        non_img_heavy = sum(1 for p in valid_prods if not p.image_heavy_flag) / len(valid_prods)
        content_score += round(non_img_heavy * 10)

        alt_ratios = []
        for p in valid_prods:
            if p.image_count == 0:
                alt_ratios.append(1.0)
            else:
                alt_ratios.append(max(0.0, (p.image_count - p.missing_alt_count) / p.image_count))
        content_score += round((sum(alt_ratios) / len(alt_ratios)) * 6)

        struct_spec_ratio = (
            sum(1 for p in valid_prods if (p.has_table or p.has_details or p.has_spec_keywords))
            / len(valid_prods)
        )
        content_score += round(struct_spec_ratio * 5)

        faq_ratio = sum(1 for p in valid_prods if p.has_faq) / len(valid_prods)
        content_score += round(faq_ratio * 4)

    # --- 4. Decision & Trust Signals (20 pts) ---
    trust_score = 0
    policy_c = check_map.get("Standard Shopify Policy Pages")
    if policy_c:
        if policy_c.status == "PASS":
            trust_score += 7
        elif policy_c.status == "WARN":
            trust_score += 3

    brand_c = check_map.get("Organization Schema & sameAs (/)")
    if brand_c:
        if brand_c.status == "PASS":
            trust_score += 4
        elif brand_c.status == "WARN":
            trust_score += 2
    else:
        trust_score += 2

    if valid_prods:
        rev_ratio = sum(1 for p in valid_prods if p.has_static_reviews) / len(valid_prods)
        trust_score += round(rev_ratio * 6)

        clean_var_ratio = sum(
            1 for p in valid_prods if not p.variant_naming_issue and not p.dirty_url_handle
        ) / len(valid_prods)
        trust_score += round(clean_var_ratio * 3)

    # --- 5. Meta & Hygiene (10 pts) ---
    meta_score = 0
    if valid_prods:
        canon_ratio = sum(1 for p in valid_prods if p.has_canonical) / len(valid_prods)
        og_ratio = sum(1 for p in valid_prods if p.has_og_meta) / len(valid_prods)
        desc_ratio = sum(1 for p in valid_prods if p.meta_desc_ok) / len(valid_prods)
        meta_score += round(canon_ratio * 4)
        meta_score += round(((og_ratio + desc_ratio) / 2) * 6)

    def _dim_status(score: int, mx: int) -> str:
        ratio = score / mx if mx else 0
        if ratio >= 0.8:
            return "PASS"
        if ratio >= 0.5:
            return "WARN"
        return "FAIL"

    dimensions = [
        DimensionScore(
            key="crawl_access",
            name_zh="入口与抓取层",
            name_en="Crawl & Access",
            score=crawl_score,
            max_score=20,
            status=_dim_status(crawl_score, 20),
            summary_zh="AI 爬虫权限、WAF/noindex 拦截、Sitemap 与 Agent 协议文件",
            summary_en="AI bot rules, WAF/noindex blocks, sitemap, and agent protocols",
        ),
        DimensionScore(
            key="structured_data",
            name_zh="结构化商品数据层",
            name_en="Structured Product Data",
            score=struct_score,
            max_score=25,
            status=_dim_status(struct_score, 25),
            summary_zh="JSON-LD 核心字段、SKU/GTIN 与价格跨源一致性",
            summary_en="JSON-LD completeness, SKU/GTIN coverage, and price sync",
        ),
        DimensionScore(
            key="content_readability",
            name_zh="内容可读性与图文陷阱层",
            name_en="Content & Spec Readability",
            score=content_score,
            max_score=25,
            status=_dim_status(content_score, 25),
            summary_zh="尺码/参数图陷阱、图片 alt、纯文本规格表与 FAQ 覆盖",
            summary_en="Infographic-heavy traps, image alt text, spec tables, and FAQs",
        ),
        DimensionScore(
            key="decision_trust",
            name_zh="导购决策与信任信号层",
            name_en="Decision & Trust Signals",
            score=trust_score,
            max_score=20,
            status=_dim_status(trust_score, 20),
            summary_zh="品牌实体 sameAs、静态可见评论、政策透明度与 URL/变体规范",
            summary_en="Brand entity sameAs, static reviews, policy clarity, and clean handles",
        ),
        DimensionScore(
            key="meta_hygiene",
            name_zh="元数据与基础规范层",
            name_en="Meta & Hygiene",
            score=meta_score,
            max_score=10,
            status=_dim_status(meta_score, 10),
            summary_zh="Canonical 规范链接、OpenGraph 与 Meta 描述质量",
            summary_en="Canonical URLs, OpenGraph tags, and meta description quality",
        ),
    ]

    total = sum(d.score for d in dimensions)
    if total >= 85:
        grade = "A"
    elif total >= 70:
        grade = "B"
    elif total >= 50:
        grade = "C"
    else:
        grade = "D"

    all_statuses = [c.status for c in checks if c.status != "SKIP"]
    for pa in product_audits:
        if (
            pa.http_status != 200
            or pa.waf_blocked
            or pa.robots_blocked_meta
            or not pa.jsonld_found
            or pa.price_mismatch
        ):
            all_statuses.append("FAIL")
        else:
            missing_key_fields = [
                k
                for k in ("price", "availability", "shippingDetails", "hasMerchantReturnPolicy", "gtin/barcode")
                if not pa.jsonld_fields.get(k, False)
            ]
            if missing_key_fields or pa.image_heavy_flag or not pa.has_static_reviews or pa.dirty_url_handle:
                all_statuses.append("WARN")
            else:
                all_statuses.append("PASS")

    return AuditScorecard(
        total_score=total,
        grade=grade,
        dimensions=dimensions,
        pass_count=all_statuses.count("PASS"),
        warn_count=all_statuses.count("WARN"),
        fail_count=all_statuses.count("FAIL"),
    )


def build_markdown_report(
    base_url: str,
    checks: list[CheckItem],
    product_audits: list[ProductAudit],
    lang: str = "zh",
    scorecard: AuditScorecard | None = None,
    site_ctx: SiteContext | None = None,
) -> str:
    from report_builder import render_markdown_report

    sc = scorecard or compute_scorecard(checks, product_audits)
    return render_markdown_report(base_url, checks, product_audits, sc, lang=lang, site_ctx=site_ctx)


def build_html_report(
    base_url: str,
    checks: list[CheckItem],
    product_audits: list[ProductAudit],
    lang: str = "zh",
    scorecard: AuditScorecard | None = None,
    site_ctx: SiteContext | None = None,
) -> str:
    from report_builder import render_html_report

    sc = scorecard or compute_scorecard(checks, product_audits)
    return render_html_report(base_url, checks, product_audits, sc, lang=lang, site_ctx=site_ctx)


def run_audit_full(
    raw_url: str,
    product_limit: int = 5,
    explicit_product_urls: list[str] | None = None,
    timeout: int = 12,
    user_agent: str = DEFAULT_USER_AGENT,
    session: requests.Session | None = None,
    lang: str = "zh",
    concurrency: int = 4,
) -> dict[str, Any]:
    """Run full audit and return structured bundle (report_md, scorecard, checks, product_audits, site_ctx)."""
    base_url = normalize_base_url(raw_url)
    sess = session or create_session(user_agent)
    if session is not None and hasattr(session, "headers"):
        session.headers.setdefault("User-Agent", user_agent)

    # Parallel site-level checks when using a real Session
    if isinstance(sess, requests.Session) and concurrency > 1:
        with ThreadPoolExecutor(max_workers=5) as pool:
            f_robots = pool.submit(check_robots, sess, base_url, timeout)
            f_home = pool.submit(check_homepage_and_brand, sess, base_url, timeout)
            f_sitemap = pool.submit(check_sitemap, sess, base_url, timeout)
            f_agents = pool.submit(check_protocol_file, sess, base_url, "/agents.md", timeout, True)
            f_llms = pool.submit(check_protocol_file, sess, base_url, "/llms.txt", timeout, False)

            robots_checks = f_robots.result()
            home_checks, site_ctx = f_home.result()
            sitemap_check, sitemap_xml = f_sitemap.result()
            agents_check = f_agents.result()
            llms_check = f_llms.result()
    else:
        robots_checks = check_robots(sess, base_url, timeout=timeout)
        home_checks, site_ctx = check_homepage_and_brand(sess, base_url, timeout=timeout)
        sitemap_check, sitemap_xml = check_sitemap(sess, base_url, timeout=timeout)
        agents_check = check_protocol_file(sess, base_url, "/agents.md", timeout=timeout, required=True)
        llms_check = check_protocol_file(sess, base_url, "/llms.txt", timeout=timeout, required=False)

    checks: list[CheckItem] = []
    checks.extend(robots_checks)
    checks.extend(home_checks)
    checks.append(sitemap_check)
    checks.append(agents_check)
    checks.append(llms_check)

    catalog_check, products = discover_products(
        sess,
        base_url,
        limit=product_limit,
        explicit_urls=explicit_product_urls or [],
        timeout=timeout,
        store_currency=site_ctx.currency,
        sitemap_xml=sitemap_xml,
    )
    checks.append(catalog_check)
    checks.extend(check_policies(sess, base_url, timeout=timeout, site_ctx=site_ctx))

    product_audits = audit_products(
        sess, products, timeout=timeout, concurrency=concurrency, site_ctx=site_ctx
    )

    # Meta Muse Agentic Checkout signal check (0 extra requests; derived from homepage + product pages)
    has_shop_pay = "Shop Pay" in (site_ctx.payment_methods or [])
    checks.append(
        CheckItem(
            "Muse Checkout",
            "Meta Muse / Shop Pay Agentic Checkout",
            "PASS" if has_shop_pay else "WARN",
            (
                f"Detected Shop Pay express checkout signal ({', '.join(site_ctx.payment_methods)}). Ready for Meta Muse in-chat checkout."
                if has_shop_pay
                else "No Shop Pay signal detected in static HTML. Meta Muse relies on Shopify Catalog + Shop Pay for frictionless in-chat purchases."
            ),
            ""
            if has_shop_pay
            else "Enable Shop Pay and verify `Sales Channels > Agentic` (Meta / Shopify Catalog sync) in Shopify Admin.",
            dimension="decision_trust",
            fix_id="" if has_shop_pay else "muse_checkout",
            priority="P1",
        )
    )

    scorecard = compute_scorecard(checks, product_audits)
    report_md = build_markdown_report(
        base_url, checks, product_audits, lang=lang, scorecard=scorecard, site_ctx=site_ctx
    )
    return {
        "base_url": base_url,
        "report_md": report_md,
        "checks": checks,
        "product_audits": product_audits,
        "scorecard": scorecard,
        "site_ctx": site_ctx,
    }


def run_audit(
    raw_url: str,
    product_limit: int = 5,
    explicit_product_urls: list[str] | None = None,
    timeout: int = 12,
    user_agent: str = DEFAULT_USER_AGENT,
    session: requests.Session | None = None,
    lang: str = "zh",
) -> tuple[str, list[CheckItem], list[ProductAudit]]:
    """Backward-compatible entry returning (report_md, checks, product_audits)."""
    res = run_audit_full(
        raw_url=raw_url,
        product_limit=product_limit,
        explicit_product_urls=explicit_product_urls,
        timeout=timeout,
        user_agent=user_agent,
        session=session,
        lang=lang,
    )
    return res["report_md"], res["checks"], res["product_audits"]


def export_json_payload(
    base_url: str,
    checks: list[CheckItem],
    product_audits: list[ProductAudit],
    scorecard: AuditScorecard,
    site_ctx: SiteContext | None = None,
) -> dict[str, Any]:
    return {
        "store_url": base_url,
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "scorecard": asdict(scorecard),
        "site_context": asdict(site_ctx) if site_ctx else {},
        "site_checks": [asdict(c) for c in checks],
        "product_audits": [asdict(p) for p in product_audits],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Deterministic static HTTP AI-readiness diagnostic for Shopify stores."
    )
    parser.add_argument(
        "urls",
        nargs="+",
        help="One or more Shopify store URLs (pass multiple URLs for competitor comparison)",
    )
    parser.add_argument(
        "-n",
        "--products",
        type=int,
        default=5,
        help="Number of products to sample per store (default: 5; use 0 to skip)",
    )
    parser.add_argument(
        "--product-url",
        action="append",
        default=[],
        help="Explicit product URL to audit (can be passed multiple times; single-store mode)",
    )
    parser.add_argument(
        "-o",
        "--output",
        help="Output Markdown file path (default: diagnosis_<domain>.md or comparison_report.md)",
    )
    parser.add_argument(
        "--html",
        help="Output HTML diagnostic report path (default: same stem as Markdown with .html)",
    )
    parser.add_argument(
        "--no-html",
        action="store_true",
        help="Disable HTML report generation",
    )
    parser.add_argument(
        "--json",
        dest="json_output",
        help="Optional path to export structured JSON diagnostic data",
    )
    parser.add_argument(
        "--lang",
        choices=("zh", "en"),
        default="zh",
        help="Report language: zh (Chinese, default) or en (English)",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=4,
        help="Concurrent HTTP workers per store (default: 4)",
    )
    parser.add_argument(
        "--min-score",
        type=int,
        default=None,
        help="CI gate: exit with code 1 if store score is below this threshold",
    )
    parser.add_argument(
        "--fail-on-p0",
        action="store_true",
        help="CI gate: exit with code 1 if any P0 critical blocker is detected",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=12,
        help="HTTP request timeout in seconds (default: 12)",
    )
    parser.add_argument(
        "--user-agent",
        default=DEFAULT_USER_AGENT,
        help="Custom User-Agent header",
    )
    args = parser.parse_args(argv)

    try:
        normalized_urls = [normalize_base_url(u) for u in args.urls]
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    from report_builder import collect_prescriptions, render_comparison_markdown

    all_results: list[dict[str, Any]] = []
    gate_failed = False

    for base_url in normalized_urls:
        res = run_audit_full(
            raw_url=base_url,
            product_limit=max(0, args.products),
            explicit_product_urls=args.product_url if len(normalized_urls) == 1 else [],
            timeout=args.timeout,
            user_agent=args.user_agent,
            lang=args.lang,
            concurrency=max(1, args.concurrency),
        )
        all_results.append(res)

        sc: AuditScorecard = res["scorecard"]
        domain_slug = re.sub(r"[^a-zA-Z0-9.-]+", "_", urlparse(base_url).netloc)
        md_path = (
            Path(args.output)
            if (args.output and len(normalized_urls) == 1)
            else Path(f"diagnosis_{domain_slug}.md")
        )
        md_path.write_text(res["report_md"], encoding="utf-8")

        html_path: Path | None = None
        if not args.no_html:
            html_path = (
                Path(args.html)
                if (args.html and len(normalized_urls) == 1)
                else md_path.with_suffix(".html")
            )
            report_html = build_html_report(
                base_url,
                res["checks"],
                res["product_audits"],
                lang=args.lang,
                scorecard=sc,
                site_ctx=res["site_ctx"],
            )
            html_path.write_text(report_html, encoding="utf-8")

        print(f"Audit complete for {base_url}")
        print(
            f"Score: {sc.total_score}/100 (Grade {sc.grade}) | "
            f"PASS: {sc.pass_count} / WARN: {sc.warn_count} / FAIL: {sc.fail_count}"
        )
        print(f"Markdown report: {md_path}")
        if html_path:
            print(f"HTML report:     {html_path}")

        if args.min_score is not None and sc.total_score < args.min_score:
            gate_failed = True
            print(f"CI Gate FAILED: {sc.total_score} < --min-score {args.min_score}", file=sys.stderr)
        if args.fail_on_p0:
            rxs = collect_prescriptions(res["checks"], res["product_audits"], res["site_ctx"])
            p0_n = sum(1 for r in rxs if r.priority == "P0")
            if p0_n > 0:
                gate_failed = True
                print(f"CI Gate FAILED: {p0_n} P0 blocker(s) found on {base_url}", file=sys.stderr)

    if len(all_results) > 1:
        comp_md = render_comparison_markdown(all_results, lang=args.lang)
        comp_path = Path(args.output or "comparison_report.md")
        comp_path.write_text(comp_md, encoding="utf-8")
        print(f"Comparison report: {comp_path}")

    if args.json_output:
        json_path = Path(args.json_output)
        if len(all_results) == 1:
            r0 = all_results[0]
            payload: Any = export_json_payload(
                r0["base_url"], r0["checks"], r0["product_audits"], r0["scorecard"], r0["site_ctx"]
            )
        else:
            payload = [
                export_json_payload(
                    r["base_url"], r["checks"], r["product_audits"], r["scorecard"], r["site_ctx"]
                )
                for r in all_results
            ]
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"JSON export:     {args.json_output}")

    return 1 if gate_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

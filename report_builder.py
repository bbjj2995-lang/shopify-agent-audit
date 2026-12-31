"""
Report builders (Markdown + standalone printable HTML + multi-store comparison)
with Agent View simulator, dynamic tech-aware prescriptions, and three-track
AI Agent handoff prompts for shopify-agent-audit.
"""

from __future__ import annotations

import datetime as dt
import html as html_lib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

if TYPE_CHECKING:
    from audit import AuditScorecard, CheckItem, ProductAudit, SiteContext


@dataclass
class Prescription:
    priority: str  # P0, P1, P2
    track: str  # A (Theme Code) or B (Shopify Admin / App)
    title_zh: str
    title_en: str
    symptom_zh: str
    symptom_en: str
    why_zh: str
    why_en: str
    action_zh: str
    action_en: str
    code_lang: str = ""
    code_snippet: str = ""


GRADE_VERDICTS = {
    "A": {
        "zh": "AI 导购友好型独立站：基础抓取、结构化数据与可读性整体过关，补齐少量细节即可吃满 AI 推荐流量。",
        "en": "Agent-Ready Storefront: Crawling, structured data, and readability are strong. Fix minor gaps to maximize AI shopping citations.",
    },
    "B": {
        "zh": "基础达标但存在导购盲区：AI 能读懂部分商品，但在运费/退货 Schema、静态评论或品牌实体上丢分，补齐 P0/P1 后推荐转化率会明显提升。",
        "en": "Functional with Blind Spots: Agents parse core catalog data, but missing shipping/return schema, static reviews, or brand entity links limit recommendation confidence.",
    },
    "C": {
        "zh": "AI 导购“半瞎”状态：存在明显的图文陷阱、结构化字段缺失或评论被 JS 隐藏，AI 很难替买家完成选品对比，容易被直接跳过。",
        "en": "Partially Blind to Agents: Significant gaps in structured data, infographic-heavy specs, or JS-hidden reviews prevent shopping agents from recommending products.",
    },
    "D": {
        "zh": "高风险状态：AI 爬虫被拦截或商品页核心结构化信息严重缺失，当下几乎无法进入 ChatGPT / Perplexity / Google AI 的候选推荐池。",
        "en": "High Risk: AI crawlers are blocked or core structured product data is severely missing, making the store largely invisible to shopping agents.",
    },
}


SNIPPET_ROBOTS = """{%- comment -%} templates/robots.txt.liquid {%- endcomment -%}
{% for group in robots.default_groups %}
  {{- group.user_agent -}}
  {% for rule in group.rules %}
    {{- rule -}}
  {% endfor %}
{% endfor %}

User-agent: OAI-SearchBot
Allow: /

User-agent: PerplexityBot
Allow: /

User-agent: ClaudeBot
Allow: /"""

SNIPPET_SPEC_DETAILS = """<!-- 放在商品详情页（或 Metafield 区块）中：不破坏视觉设计，同时让 AI 导购 100% 读懂硬参数 -->
<details open>
  <summary><strong>Technical Specifications &amp; Sizing（核心参数与尺码）</strong></summary>
  <table>
    <tbody>
      <tr><th>Material（材质）</th><td>Fill real material</td></tr>
      <tr><th>Dimensions / Weight（尺寸/重量）</th><td>Fill real dimensions &amp; weight</td></tr>
      <tr><th>Compatibility（适用/兼容）</th><td>Fill real compatibility</td></tr>
      <tr><th>Warranty（质保）</th><td>Fill real warranty terms</td></tr>
    </tbody>
  </table>
</details>"""

SNIPPET_FAQ = """<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@type": "FAQPage",
  "mainEntity": [
    {
      "@type": "Question",
      "name": "How long does shipping take and what is the return window?",
      "acceptedAnswer": {
        "@type": "Answer",
        "text": "Replace with your real shipping timeframe and return policy."
      }
    }
  ]
}
</script>"""

SNIPPET_AGENTS_MD = """# Store Guide for AI Shopping Agents

- **Brand**: Your Brand Name
- **Specialty**: One-sentence summary of what you sell and who it is for.
- **Shipping**: State real delivery days & free shipping threshold.
- **Returns**: State real return window (see `/policies/refund-policy`).
- **Catalog Feed**: `/products.json` and `/sitemap.xml`"""


def _build_dynamic_jsonld_snippet(site_ctx: SiteContext | None) -> str:
    currency = (site_ctx.currency if site_ctx and site_ctx.currency else None) or "USD"
    return_days = (
        site_ctx.return_days_extracted
        if site_ctx and site_ctx.return_days_extracted
        else 30
    )
    return f"""{{%- comment -%}} 增量补丁：请先在主题中搜索现有 application/ld+json，将以下字段合并进现有 Product offers，切勿输出两份重复 Product Schema {{%- endcomment -%}}
"shippingDetails": {{
  "@type": "OfferShippingDetails",
  "shippingRate": {{ "@type": "MonetaryAmount", "value": "0", "currency": "{currency}" }},
  "deliveryTime": {{
    "@type": "ShippingDeliveryTime",
    "handlingTime": {{ "@type": "QuantitativeValue", "minValue": 1, "maxValue": 2, "unitCode": "DAY" }},
    "transitTime": {{ "@type": "QuantitativeValue", "minValue": 3, "maxValue": 5, "unitCode": "DAY" }}
  }}
}},
"hasMerchantReturnPolicy": {{
  "@type": "MerchantReturnPolicy",
  "returnPolicyCategory": "https://schema.org/MerchantReturnFiniteReturnWindow",
  "merchantReturnDays": {return_days},
  "returnMethod": "https://schema.org/ReturnByMail"
}}"""


def _build_dynamic_org_snippet(base_url: str, site_ctx: SiteContext | None) -> str:
    domain = urlparse(base_url).netloc
    links = []
    if site_ctx:
        links = list(dict.fromkeys((site_ctx.org_same_as or []) + (site_ctx.footer_social_links or [])))[:6]
    if not links:
        links = [
            f"https://www.instagram.com/{domain.split('.')[0]}",
            f"https://www.youtube.com/@{domain.split('.')[0]}",
        ]
    same_as_json = json.dumps(links, indent=4, ensure_ascii=False)
    return f"""<script type="application/ld+json">
{{
  "@context": "https://schema.org",
  "@type": "OnlineStore",
  "name": "{{{{ shop.name | escape }}}}",
  "url": "{base_url}",
  "sameAs": {same_as_json}
}}
</script>"""


def _escape_md_cell(text: str) -> str:
    return (
        str(text or "")
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("|", "\\|")
        .replace("[", "\\[")
        .replace("]", "\\]")
    )


def collect_prescriptions(
    checks: list[CheckItem],
    product_audits: list[ProductAudit],
    site_ctx: SiteContext | None = None,
    base_url: str = "",
) -> list[Prescription]:
    """Generate deduplicated, priority-sorted P0/P1/P2 remediation prescriptions."""
    items: list[Prescription] = []
    check_map = {c.name: c for c in checks}
    valid_prods = [p for p in product_audits if p.http_status == 200 and not p.waf_blocked]
    currency_label = (site_ctx.currency if site_ctx and site_ctx.currency else None) or "USD"

    # 1. Robots / noindex blocking (P0)
    robots_c = check_map.get("AI Bot Access (/robots.txt)")
    noindex_prods = [p for p in valid_prods if p.robots_blocked_meta]
    if (robots_c and robots_c.status == "FAIL") or (site_ctx and site_ctx.robots_meta_blocked) or noindex_prods:
        detail = robots_c.detail if (robots_c and robots_c.status == "FAIL") else "检测到页面级 `noindex` / `noai` 指令。"
        items.append(
            Prescription(
                priority="P0",
                track="A",
                title_zh="解除 /robots.txt 或页面级 noindex/noai 对 AI 导购爬虫的封禁",
                title_en="Unblock AI Shopping Bots in /robots.txt or Robots Meta",
                symptom_zh=detail,
                symptom_en=detail,
                why_zh="OpenAI / Perplexity / Claude 等导购 Agent 严格遵守 robots.txt 与 noindex/noai；一旦封禁，商品直接退出实时推荐池。",
                why_en="AI shopping agents respect robots.txt and noindex/noai directives, removing blocked pages from live product retrieval.",
                action_zh="检查 `templates/robots.txt.liquid` 与 `<meta name='robots'>`，确保 `/` 和 `/products/` 允许主流 AI 爬虫抓取。",
                action_en="Edit `templates/robots.txt.liquid` and remove restrictive `noindex`/`noai` headers or meta tags on `/` and `/products/`.",
                code_lang="liquid",
                code_snippet=SNIPPET_ROBOTS,
            )
        )

    # 2. Password protection vs WAF (P0)
    waf_c = check_map.get("Storefront & WAF Accessibility (/)")
    waf_prods = [p for p in product_audits if p.waf_blocked]
    is_password_locked = bool(waf_c and waf_c.status == "FAIL" and "/password" in waf_c.detail.lower())
    if is_password_locked:
        items.append(
            Prescription(
                priority="P0",
                track="B",
                title_zh="关闭 Shopify 前台密码保护（/password）",
                title_en="Remove Storefront Password Protection (/password)",
                symptom_zh=waf_c.detail,
                symptom_en=waf_c.detail,
                why_zh="店铺开启密码保护时，所有访客、搜索引擎和 AI 导购爬虫都会被拦在 `/password` 之外，无法抓取任何商品与政策。",
                why_en="While password-protected, all shoppers, search engines, and AI agents are redirected to `/password`.",
                action_zh="在 Shopify 后台进入 `Online Store > Preferences > Password protection`，取消密码限制后保存。",
                action_en="Disable password restriction in Shopify Admin `Online Store > Preferences > Password protection`.",
            )
        )
    elif (waf_c and waf_c.status == "FAIL" and not (site_ctx and site_ctx.robots_meta_blocked)) or waf_prods:
        items.append(
            Prescription(
                priority="P0",
                track="B",
                title_zh="放行 Cloudflare / WAF 对静态爬虫的拦截",
                title_en="Fix Cloudflare / WAF Blocking on Static Requests",
                symptom_zh=(waf_c.detail if waf_c and waf_c.status == "FAIL" else f"{len(waf_prods)} 个商品页被 WAF/反爬挑战拦截。"),
                symptom_en=(waf_c.detail if waf_c and waf_c.status == "FAIL" else f"{len(waf_prods)} product pages hit WAF challenges."),
                why_zh="大多数 AI 检索爬虫不执行复杂 JS 挑战；触发 Cloudflare 403/JS 验证页时，Agent 只能拿到空白验证页。",
                why_en="Most AI retrieval bots do not solve JS/CAPTCHA challenges, returning empty verification pages.",
                action_zh="检查 Cloudflare Bot Fight Mode / WAF 规则，为 Verified Bots（含 OAI-SearchBot、PerplexityBot、ClaudeBot）添加放行规则。",
                action_en="Allowlist verified AI search/shopping bots in Cloudflare Bot Fight Mode / WAF rules.",
            )
        )

    # 3. Price mismatch (P0)
    mismatch_prods = [p for p in valid_prods if p.price_mismatch]
    if mismatch_prods:
        names = ", ".join(p.title[:28] for p in mismatch_prods[:3])
        items.append(
            Prescription(
                priority="P0",
                track="A",
                title_zh="修复 `/products.json` 与 `JSON-LD` 价格不一致",
                title_en="Fix Price Mismatch Between /products.json and JSON-LD",
                symptom_zh=f"{len(mismatch_prods)}/{len(valid_prods)} 个抽样商品价格不一致（如：{names}）。",
                symptom_en=f"{len(mismatch_prods)}/{len(valid_prods)} sampled products show conflicting prices (e.g., {names}).",
                why_zh="价格打架会直接触发 Google Merchant Center 拒审，也会让 AI 导购判定价格不可信从而放弃推荐。",
                why_en="Conflicting prices trigger Merchant Center disapprovals and cause shopping agents to distrust your offer.",
                action_zh="检查主题 JSON-LD 模板，统一用 `selected_or_first_available_variant.price` 动态输出并与目录价格保持同步。",
                action_en="Update your theme's JSON-LD template to output live variant prices consistently with Shopify's catalog feed.",
            )
        )

    # 4. Missing or broken Product JSON-LD (P0)
    no_jsonld = [p for p in valid_prods if not p.jsonld_found]
    broken_jsonld = [p for p in valid_prods if p.jsonld_broken_blocks > 0]
    if no_jsonld or broken_jsonld:
        items.append(
            Prescription(
                priority="P0",
                track="A",
                title_zh="补齐或修复服务端渲染的 Product JSON-LD",
                title_en="Add or Repair Server-Rendered Product JSON-LD Schema",
                symptom_zh=(
                    f"{len(no_jsonld)}/{len(valid_prods)} 个商品页缺少 `Product` JSON-LD，"
                    f"{len(broken_jsonld)} 个商品页存在 JSON 语法损坏的 `<script type='application/ld+json'>` 块。"
                ),
                symptom_en=(
                    f"{len(no_jsonld)}/{len(valid_prods)} pages lack `Product` JSON-LD; "
                    f"{len(broken_jsonld)} pages have malformed JSON-LD script blocks."
                ),
                why_zh="JSON-LD 是 AI 导购提取价格、库存、品牌、运费和退货政策的第一信源；语法损坏或缺失会导致整块数据被丢弃。",
                why_en="JSON-LD is the primary machine-readable source for price, stock, shipping, and returns; malformed blocks are silently dropped.",
                action_zh="检查主题 `sections/main-product.liquid` 中 JSON-LD 的 Liquid 转义（使用 `| json` 过滤器），确保服务端直接输出合法 JSON。",
                action_en="Fix Liquid JSON escaping (`| json`) in `sections/main-product.liquid` and render valid Product JSON-LD server-side.",
                code_lang="liquid",
                code_snippet=_build_dynamic_jsonld_snippet(site_ctx),
            )
        )

    # 5. Infographic-heavy / specs trapped in images (P0/P1)
    img_heavy_prods = [p for p in valid_prods if p.image_heavy_flag]
    all_traps = list(dict.fromkeys(t for p in valid_prods for t in p.spec_image_traps))[:5]
    no_spec_prods = [p for p in valid_prods if not (p.has_table or p.has_details)]
    if img_heavy_prods or all_traps or (valid_prods and len(no_spec_prods) == len(valid_prods)):
        prio = "P0" if (img_heavy_prods or all_traps) else "P1"
        trap_note = f"；疑似参数/尺码图：`{', '.join(all_traps)}`" if all_traps else ""
        trap_note_en = f"; suspected spec/size images: `{', '.join(all_traps)}`" if all_traps else ""
        items.append(
            Prescription(
                priority=prio,
                track="A",
                title_zh="破解“参数/尺码全在图片里”陷阱：补充纯文本规格表",
                title_en="Fix Infographic-Heavy Specs: Add Plain-Text Spec Tables",
                symptom_zh=(
                    f"{len(img_heavy_prods)}/{len(valid_prods)} 个商品页存在重图轻文风险，"
                    f"{len(no_spec_prods)}/{len(valid_prods)} 个缺少纯文本规格表（`<table>` / 规格 `<details>`）{trap_note}。"
                ),
                symptom_en=(
                    f"{len(img_heavy_prods)}/{len(valid_prods)} pages flagged image-heavy; "
                    f"{len(no_spec_prods)}/{len(valid_prods)} lack plain-text spec blocks{trap_note_en}."
                ),
                why_zh="导购 Agent 检索商品时默认只读文本和 HTML 结构，不会对详情页长图/尺码图逐张 OCR；参数画在图里等于主动向 AI 隐身。",
                why_en="Shopping agents index text and HTML structure—not specs baked into size-chart or infographic images.",
                action_zh="保留现有视觉图片不变，在商品描述底部或 Metafield 区块增加一个 `<details>` 折叠规格表（内含 HTML `<table>`），用纯文本写清尺寸、重量、材质、兼容型号、尺码对照。",
                action_en="Keep visual images intact and add a collapsible `<details>` + `<table>` technical specs block in plain text.",
                code_lang="html",
                code_snippet=SNIPPET_SPEC_DETAILS,
            )
        )

    # 6. Missing shippingDetails / hasMerchantReturnPolicy (P1)
    missing_ship_ret = [
        p
        for p in valid_prods
        if p.jsonld_found
        and (
            not p.jsonld_fields.get("shippingDetails")
            or not p.jsonld_fields.get("hasMerchantReturnPolicy")
        )
    ]
    if missing_ship_ret:
        ret_hint = (
            f"（已从政策页识别到退货期 {site_ctx.return_days_extracted} 天，主币种 {currency_label}）"
            if (site_ctx and site_ctx.return_days_extracted)
            else f"（检测主币种：{currency_label}）"
        )
        items.append(
            Prescription(
                priority="P1",
                track="A",
                title_zh="在现有商品 JSON-LD 中增量补齐运费（shippingDetails）与退货政策（hasMerchantReturnPolicy）",
                title_en="Patch shippingDetails & hasMerchantReturnPolicy into Existing Product JSON-LD",
                symptom_zh=f"{len(missing_ship_ret)}/{len(valid_prods)} 个商品的 JSON-LD 缺少运费或退货结构化字段{ret_hint}。",
                symptom_en=f"{len(missing_ship_ret)}/{len(valid_prods)} products omit `shippingDetails` or `hasMerchantReturnPolicy` (currency: {currency_label}).",
                why_zh="用户问 AI“帮我找包邮且支持 30 天退货的 XX”时，缺少这两个字段的商品会被直接过滤。",
                why_en="When buyers filter by shipping cost or return window in AI chat, offers missing these schema fields get filtered out.",
                action_zh=f"在主题现有 `Product` JSON-LD 的 `offers` 内增量补充 `OfferShippingDetails` 与 `MerchantReturnPolicy`（注意使用真实币种 `{currency_label}`，严禁新建重复的 Product Schema）。",
                action_en=f"Patch `OfferShippingDetails` and `MerchantReturnPolicy` into your existing `offers` block using `{currency_label}` (do not duplicate the Product JSON-LD script).",
                code_lang="liquid",
                code_snippet=_build_dynamic_jsonld_snippet(site_ctx),
            )
        )

    # 7. Brand Entity Organization + sameAs (P1)
    brand_c = check_map.get("Organization Schema & sameAs (/)")
    if brand_c and brand_c.status != "PASS":
        items.append(
            Prescription(
                priority="P1",
                track="A",
                title_zh="补齐首页品牌实体 `OnlineStore / Organization` Schema 与 `sameAs` 信任锚点",
                title_en="Add Homepage `OnlineStore / Organization` Schema with `sameAs` Trust Links",
                symptom_zh=brand_c.detail,
                symptom_en=brand_c.detail,
                why_zh="2026 年导购 Agent 推荐独立站前会先做品牌实体消歧（防野鸡站）；`sameAs` 把官网与 Instagram / YouTube / TikTok / Trustpilot 绑定，大幅提升 AI 信任分。",
                why_en="Shopping agents verify merchant legitimacy via entity disambiguation; `sameAs` links connect your store to official social and Trustpilot profiles.",
                action_zh="在首页模板（`layout/theme.liquid` 或首页 section）补充 `OnlineStore` JSON-LD，并将页脚已有的官方社媒/评测链接填入 `sameAs`。",
                action_en="Add `OnlineStore` JSON-LD on the homepage with `sameAs` populated from your official social and review profiles.",
                code_lang="html",
                code_snippet=_build_dynamic_org_snippet(base_url or "https://your-store.com", site_ctx),
            )
        )

    # 8. Static reviews hidden behind JS (P1)
    no_reviews = [p for p in valid_prods if not p.has_static_reviews]
    if valid_prods and len(no_reviews) == len(valid_prods):
        app_hint_zh = (
            f"检测到评论插件：`{', '.join(site_ctx.review_apps)}`，请直接在该插件后台开启 Rich Snippets / JSON-LD 服务端输出。"
            if (site_ctx and site_ctx.review_apps)
            else "在所用评论插件（如 Judge.me / Loox / Yotpo / Okendo）后台开启 `JSON-LD / Rich Snippets` 服务端输出。"
        )
        app_hint_en = (
            f"Detected review app(s): `{', '.join(site_ctx.review_apps)}`. Enable server-side JSON-LD Rich Snippets in app settings."
            if (site_ctx and site_ctx.review_apps)
            else "Enable server-side JSON-LD Rich Snippets in your review app (Judge.me, Loox, Yotpo, Okendo, etc.)."
        )
        items.append(
            Prescription(
                priority="P1",
                track="B",
                title_zh="让商品评分与评论在静态 HTML 中可见（避免被 JS 插件藏起来）",
                title_en="Expose Product Ratings & Reviews in Static HTML / JSON-LD",
                symptom_zh=f"{len(no_reviews)}/{len(valid_prods)} 个商品页在初始 HTML 和 JSON-LD 中均未检测到评分/评论信号。",
                symptom_en=f"{len(no_reviews)}/{len(valid_prods)} product pages expose no ratings or reviews in initial HTML/JSON-LD.",
                why_zh="评论插件默认前端 JS 异步加载时，静态 AI 爬虫看到的是“0 评价商品”，信任度大打折扣。",
                why_en="Client-side JS review widgets make your products appear to have zero reviews to static AI crawlers.",
                action_zh=app_hint_zh,
                action_en=app_hint_en,
            )
        )

    # 9. Missing image alt text (P1 - aligned threshold with table warnings!)
    total_imgs = sum(p.image_count for p in valid_prods)
    total_missing_alt = sum(p.missing_alt_count for p in valid_prods)
    alt_warn_prods = [p for p in valid_prods if p.missing_alt_count >= 3]
    if total_imgs > 0 and ((total_missing_alt / total_imgs) >= 0.10 or len(alt_warn_prods) > 0):
        pct = round(total_missing_alt / total_imgs * 100)
        sample_files = list(dict.fromkeys(f for p in valid_prods for f in p.missing_alt_samples))[:5]
        sample_note = f"（样例图片：`{', '.join(sample_files)}`）" if sample_files else ""
        items.append(
            Prescription(
                priority="P1",
                track="B",
                title_zh="批量补全商品图与详情图的描述性 `alt` 文本",
                title_en="Populate Descriptive `alt` Text on Product & Spec Images",
                symptom_zh=f"抽样商品共 {total_imgs} 张内容图，其中 {total_missing_alt} 张（{pct}%）缺少有效 `alt` 文本{sample_note}。",
                symptom_en=f"{total_missing_alt}/{total_imgs} ({pct}%) product images lack descriptive `alt` text.",
                why_zh="`alt` 文本是 AI 在不看原图时理解图片内容（角度、颜色、使用场景、细节图）的直接依据。",
                why_en="`alt` text is the primary cue for non-vision crawlers to understand product angles, colors, use cases, and diagrams.",
                action_zh="在 Shopify 后台商品媒体库中，为缺失 `alt` 的主图和详情图填写“产品名 + 核心特征/场景/尺寸说明”。",
                action_en="Fill concise, descriptive `alt` text (product name + color/angle/key spec) in Shopify Admin Media.",
            )
        )

    # 10. Missing GTIN / SKU (P1)
    missing_gtin_prods = [
        p for p in valid_prods if p.jsonld_found and not p.jsonld_fields.get("gtin/barcode")
    ]
    cat_c = check_map.get("/products.json")
    if missing_gtin_prods or (cat_c and cat_c.status == "WARN" and "Barcode/GTIN" in cat_c.detail):
        items.append(
            Prescription(
                priority="P1",
                track="B",
                title_zh="补全商品 SKU 与国际条码（GTIN / UPC / EAN）",
                title_en="Populate Variant SKU and GTIN / Barcode Identifiers",
                symptom_zh="商品目录或 JSON-LD 中普遍缺少 Barcode / GTIN 字段。",
                symptom_en="Barcode / GTIN identifiers are missing across catalog feed or JSON-LD.",
                why_zh="GTIN 是 AI 导购跨平台识别同款商品并聚合站外测评（Reddit/YouTube/媒体评测）的身份证号。",
                why_en="GTIN lets shopping agents match your exact SKU against third-party reviews and product knowledge graphs.",
                action_zh="在 Shopify 商品变体设置中填入真实的 SKU 和 Barcode（自有品牌若无 GTIN，则确保 `brand` + `mpn`/`sku` 完整）。",
                action_en="Fill real SKU and Barcode (UPC/EAN/GTIN) in Shopify variants, and expose `gtin` / `sku` / `brand` in JSON-LD.",
            )
        )

    # 11. Dirty URL handles (P2)
    dirty_prods = [p for p in valid_prods if p.dirty_url_handle]
    if dirty_prods:
        bad_urls = ", ".join(p.url for p in dirty_prods[:3])
        items.append(
            Prescription(
                priority="P2",
                track="B",
                title_zh="清理含特殊编码字符的商品 URL Handle（如 `™` / `%E2%84%A2`）",
                title_en="Clean Non-ASCII / Encoded Characters in Product URL Handles",
                symptom_zh=f"检测到 {len(dirty_prods)} 个商品 URL 包含非 ASCII 编码字符（如：{bad_urls}）。",
                symptom_en=f"{len(dirty_prods)} product URLs contain non-ASCII encoded characters (e.g., {bad_urls}).",
                why_zh="URL 中包含 `™` 等转义编码字符容易在 AI 对话引用、Markdown 链接渲染或第三方 feed 同步时断链。",
                why_en="Encoded symbols like `%E2%84%A2` (`™`) frequently break citations in AI chat links and feed syncs.",
                action_zh="在 Shopify 商品页底部 `Search engine listing > URL handle` 中改为纯英文小写连字符格式，并勾选自动创建 301 重定向。",
                action_en="Normalize URL handles to lowercase ASCII hyphens in Shopify Admin and keep automatic 301 redirects enabled.",
            )
        )

    # 12. Policy pages missing or vague (P0/P1)
    policy_c = check_map.get("Standard Shopify Policy Pages")
    if policy_c and policy_c.status in ("WARN", "FAIL"):
        items.append(
            Prescription(
                priority="P0" if policy_c.status == "FAIL" else "P1",
                track="B",
                title_zh="完善 4 大标准政策页并在正文写明具体天数/运费门槛",
                title_en="Publish Complete Standard Policy Pages with Explicit Timeframes",
                symptom_zh=policy_c.detail,
                symptom_en=policy_c.detail,
                why_zh="AI 导购会抓取 `/policies/shipping-policy` 和 `/policies/refund-policy` 验证履约可靠性；缺失或套话会让 Agent 无法回答“几天到货、能不能退”。",
                why_en="Agents verify fulfillment reliability via `/policies/*`; missing or vague body text blocks delivery/return answers.",
                action_zh="在 Shopify 后台 `Settings > Policies` 补齐 4 份政策，用纯文本写清发货时效、物流天数、包邮门槛和退换货天数。",
                action_en="Publish all 4 policies under Shopify `Settings > Policies` with explicit shipping windows and return days.",
            )
        )

    # 13. FAQ block missing (P2)
    no_faq = [p for p in valid_prods if not p.has_faq]
    if valid_prods and len(no_faq) == len(valid_prods):
        items.append(
            Prescription(
                priority="P2",
                track="A",
                title_zh="在核心商品页增加问答区块与 `FAQPage` Schema",
                title_en="Add Product FAQ Section & `FAQPage` Structured Data",
                symptom_zh="抽样商品页均未检测到 `FAQPage` Schema 或常见问答区块。",
                symptom_en="None of the sampled product pages include `FAQPage` schema or visible Q&A sections.",
                why_zh="买家在 ChatGPT/Perplexity 里提问天生是“问答句式”；带 FAQ 的页面最容易被 AI 原文引用。",
                why_en="Shoppers query AI in natural questions. Pages with crisp Q&A blocks earn the highest citation rates.",
                action_zh="整理客服最高频的 3-5 个售前问题，放在主推商品页底部并用 `FAQPage` JSON-LD 标记。",
                action_en="Add top 3-5 pre-purchase questions on flagship product pages and mark them up with `FAQPage` JSON-LD.",
                code_lang="html",
                code_snippet=SNIPPET_FAQ,
            )
        )

    # 14. /agents.md missing (P2)
    agents_c = check_map.get("/agents.md")
    if agents_c and agents_c.status != "PASS":
        items.append(
            Prescription(
                priority="P2",
                track="A",
                title_zh="上线纯文本 `/agents.md`（站点 AI 导购说明书）",
                title_en="Publish Plain-Text `/agents.md` Store Guide for AI Agents",
                symptom_zh=agents_c.detail,
                symptom_en=agents_c.detail,
                why_zh="`/agents.md` 用一页纯 Markdown 向 AI 清晰交代品牌定位、主推系列、运费退货规则和目录入口。",
                why_en="`/agents.md` gives AI agents a concise overview of your brand, flagship collections, and fulfillment rules.",
                action_zh="配置 `/agents.md` 返回 `text/markdown`（避免返回 200 HTML 软 404）。",
                action_en="Serve a real `text/markdown` document at `/agents.md` instead of an HTML soft-404 fallback.",
                code_lang="markdown",
                code_snippet=SNIPPET_AGENTS_MD,
            )
        )

    # 15. Meta Muse specific checks: Shop Pay, product_type, top-6k specs, variant images (P1)
    muse_c = check_map.get("Meta Muse / Shop Pay Agentic Checkout")
    if muse_c and muse_c.status != "PASS":
        items.append(
            Prescription(
                priority="P1",
                track="B",
                title_zh="开启 Shop Pay 并核查 Shopify Agentic 渠道（适配 Meta Muse 聊天内结账）",
                title_en="Enable Shop Pay & Verify Shopify Agentic Channel for Meta Muse Checkout",
                symptom_zh=muse_c.detail,
                symptom_en=muse_c.detail,
                why_zh="Meta Muse 购物者在对话里直接下单时，核心依赖 Shopify Catalog 同步与 Shop Pay 一键结账；未开启会直接流失高意向 AI 订单。",
                why_en="Meta Muse completes in-chat purchases via Shopify Catalog and Shop Pay. Missing express checkout adds friction and drops conversion.",
                action_zh="在 Shopify 后台开启 `Shop Pay`，并进入 `Sales Channels > Agentic` 确认主力商品已同步至 Meta / AI 购物渠道。",
                action_en="Enable `Shop Pay` in Shopify Payments and confirm flagship collections are active under `Sales Channels > Agentic`.",
            )
        )

    missing_ptype = [p for p in valid_prods if not p.catalog_product_type]
    weak_top6k = [p for p in valid_prods if not p.muse_top6k_specs_ok]
    unmapped_var_imgs = [p for p in valid_prods if p.variant_image_mapped is False]
    if valid_prods and (len(missing_ptype) >= max(1, len(valid_prods) // 2) or weak_top6k or unmapped_var_imgs):
        muse_gaps_zh = []
        muse_gaps_en = []
        if missing_ptype:
            muse_gaps_zh.append(f"{len(missing_ptype)}/{len(valid_prods)} 个商品缺少标准类目/product_type")
            muse_gaps_en.append(f"{len(missing_ptype)}/{len(valid_prods)} products missing product_type/category")
        if weak_top6k:
            muse_gaps_zh.append(f"{len(weak_top6k)}/{len(valid_prods)} 个商品描述前 6,000 字符缺少清晰硬参数/材质/尺码信息")
            muse_gaps_en.append(f"{len(weak_top6k)}/{len(valid_prods)} products lack clear specs/materials in the first 6,000 chars")
        if unmapped_var_imgs:
            muse_gaps_zh.append(f"{len(unmapped_var_imgs)} 个多变体商品未给各变体绑定独立图片")
            muse_gaps_en.append(f"{len(unmapped_var_imgs)} multi-variant products lack variant-specific images")
        items.append(
            Prescription(
                priority="P1",
                track="B",
                title_zh="按 Meta Muse 选购策略优化商品类目、前 6,000 字符硬参数与变体图映射",
                title_en="Optimize Product Categories, Top-6,000-Char Specs & Variant Images for Meta Muse",
                symptom_zh="；".join(muse_gaps_zh) + "。",
                symptom_en="; ".join(muse_gaps_en) + ".",
                why_zh="Meta Muse 通过 Shopify Catalog 做跨店筛选与比价：依赖标准类目归类、优先解析描述前 6,000 字符里的材质/尺寸/包装清单，并要求多变体绑定独立图片与实时库存。",
                why_en="Meta Muse filters and compares stores via Shopify Catalog: it relies on standard categories, prioritizes the first 6,000 description characters for specs/box contents, and expects distinct variant images.",
                action_zh="在 Shopify 后台为每个商品填全 `Category`（标准商品类目）与 `Product type`，把核心材质/尺寸/适用场景/包装清单写进描述前 6,000 字符，并为每个颜色/款式变体绑定对应图片及 Metafield Catalog Mapping。",
                action_en="Map Shopify Standard Categories + `product_type`, put materials/dimensions/use-cases/what's-in-the-box in the first 6,000 chars, and assign variant-specific images plus Metafield Catalog Mapping.",
            )
        )

    # 16. Meta hygiene (P2)
    meta_issues = [p for p in valid_prods if not (p.has_canonical and p.has_og_meta and p.meta_desc_ok)]
    if meta_issues:
        items.append(
            Prescription(
                priority="P2",
                track="A",
                title_zh="补齐商品页 Canonical、OpenGraph 与 Meta 描述",
                title_en="Fix Missing Canonical, OpenGraph, or Thin Meta Descriptions",
                symptom_zh=f"{len(meta_issues)}/{len(valid_prods)} 个商品页存在 Canonical、OpenGraph 标签缺失或 Meta 描述过短（<40 字符）。",
                symptom_en=f"{len(meta_issues)}/{len(valid_prods)} product pages have missing canonical/OG tags or thin meta descriptions (<40 chars).",
                why_zh="规范链接防止变体 URL 稀释权重；完整的 OG 与 Meta 描述决定商品被 AI 卡片引用时的标题与摘要质量。",
                why_en="Canonical URLs prevent variant duplication, while OG and meta descriptions shape AI preview cards.",
                action_zh="确保主题 `<head>` 输出 `<link rel=\"canonical\">`、`og:title/description/image`，并在 SEO 设置中写清 120-160 字符的商品摘要。",
                action_en="Ensure `<head>` outputs canonical + OG tags and write 120-160 char product meta descriptions.",
            )
        )

    prio_order = {"P0": 0, "P1": 1, "P2": 2}
    items.sort(key=lambda x: (prio_order.get(x.priority, 9), x.track))
    return items


def _build_agent_view_rows(
    product_audits: list[ProductAudit], site_ctx: SiteContext | None, lang: str = "zh"
) -> tuple[ProductAudit | None, list[tuple[str, str, bool]]]:
    """Select flagship sampled product and build 'What AI Shopping Agents See' field rows."""
    valid = [p for p in product_audits if p.http_status == 200 and not p.waf_blocked]
    if not valid:
        return None, []
    # Prefer the richest product (e.g., highest word count or first valid)
    pa = max(valid, key=lambda x: (x.jsonld_found, x.word_count))
    zh = lang == "zh"

    price_val = (
        f"{pa.jsonld_currencies[0] if pa.jsonld_currencies else (site_ctx.currency or '')} {pa.jsonld_prices[0]}".strip()
        if pa.jsonld_prices
        else ("[AI 看不见]" if zh else "[Invisible to AI]")
    )
    avail_val = pa.jsonld_availability or ("[AI 看不见]" if zh else "[Invisible to AI]")
    ship_ok = bool(pa.jsonld_fields.get("shippingDetails"))
    ret_ok = bool(pa.jsonld_fields.get("hasMerchantReturnPolicy"))
    gtin_ok = bool(pa.jsonld_fields.get("gtin/barcode"))
    rev_val = (
        f"{pa.rating_value or '-'}★ ({pa.review_count or '-'} reviews)"
        if pa.has_static_reviews
        else ("[AI 看到 0 评论 — 可能被 JS 隐藏]" if zh else "[0 reviews seen — likely JS-hidden]")
    )
    spec_ok = pa.has_table or pa.has_details
    spec_val = (
        ("有结构化规格块" if zh else "Structured spec block found")
        if spec_ok
        else (
            f"[无规格表，疑似参数图: {', '.join(pa.spec_image_traps)}]"
            if pa.spec_image_traps
            else ("[未检测到纯文本规格表]" if zh else "[No plain-text spec table]")
        )
    )
    faq_val = ("已配置" if zh else "Present") if pa.has_faq else ("[缺失]" if zh else "[Missing]")

    rows = [
        ("商品标题" if zh else "Title", pa.title, bool(pa.title)),
        ("品牌实体" if zh else "Brand", pa.jsonld_brand or ("[缺失]" if zh else "[Missing]"), bool(pa.jsonld_brand)),
        ("价格与币种" if zh else "Price & Currency", price_val, bool(pa.jsonld_prices)),
        ("库存状态" if zh else "Availability", avail_val, bool(pa.jsonld_availability)),
        ("国际条码 (GTIN)" if zh else "GTIN / Barcode", ("已提供" if zh else "Present") if gtin_ok else ("[缺失 — 无法聚合站外评测]" if zh else "[Missing]"), gtin_ok),
        ("运费规则 (Schema)" if zh else "Shipping Schema", ("已结构化" if zh else "Structured") if ship_ok else ("[AI 看不见 — 无法参与包邮筛选]" if zh else "[Invisible to AI]"), ship_ok),
        ("退货政策 (Schema)" if zh else "Return Schema", ("已结构化" if zh else "Structured") if ret_ok else ("[AI 看不见 — 无法确认退货天数]" if zh else "[Invisible to AI]"), ret_ok),
        ("评分与口碑" if zh else "Ratings & Reviews", rev_val, pa.has_static_reviews),
        ("纯文本规格参数" if zh else "Plain-Text Specs", spec_val, spec_ok),
        ("售前 FAQ" if zh else "Product FAQ", faq_val, pa.has_faq),
    ]
    return pa, rows


def _build_muse_readiness_rows(
    checks: list[CheckItem],
    product_audits: list[ProductAudit],
    site_ctx: SiteContext | None,
    lang: str = "zh",
) -> list[tuple[str, str, bool]]:
    """Build Meta Muse shopping-agent strategy readiness checklist rows."""
    zh = lang == "zh"
    check_map = {c.name: c for c in checks}
    valid = [p for p in product_audits if p.http_status == 200 and not p.waf_blocked]

    robots_c = check_map.get("AI Bot Access (/robots.txt)")
    meta_bot_ok = bool(robots_c and robots_c.status == "PASS")
    shop_pay_ok = bool(site_ctx and "Shop Pay" in (site_ctx.payment_methods or []))
    policy_c = check_map.get("Standard Shopify Policy Pages")
    policy_ok = bool(policy_c and policy_c.status == "PASS")

    ptype_ok_n = sum(1 for p in valid if p.catalog_product_type)
    top6k_ok_n = sum(1 for p in valid if p.muse_top6k_specs_ok)
    title_ok_n = sum(1 for p in valid if p.muse_title_clear)
    multi_var = [p for p in valid if p.variant_image_mapped is not None]
    var_img_ok = all(p.variant_image_mapped for p in multi_var) if multi_var else True

    total = len(valid)
    return [
        (
            "Meta 爬虫放行 (Meta-ExternalAgent)" if zh else "Meta Crawler Access (Meta-ExternalAgent)",
            ("已放行" if zh else "Allowed") if meta_bot_ok else ("存在拦截，需检查 /robots.txt" if zh else "Blocked in /robots.txt"),
            meta_bot_ok,
        ),
        (
            "Shop Pay 聊天内一键结账信号" if zh else "Shop Pay In-Chat Checkout Signal",
            ("已检出 Shop Pay" if zh else "Shop Pay detected") if shop_pay_ok else ("未检出 Shop Pay（Muse 下单有阻力）" if zh else "Shop Pay not detected"),
            shop_pay_ok,
        ),
        (
            "商品标准类目 (product_type)" if zh else "Product Category / Type Coverage",
            (f"{ptype_ok_n}/{total} 个商品已填" if zh else f"{ptype_ok_n}/{total} populated") if total else ("无样本" if zh else "No sample"),
            total > 0 and ptype_ok_n == total,
        ),
        (
            "描述前 6,000 字符硬参数覆盖" if zh else "Top-6,000-Char Spec & Material Coverage",
            (f"{top6k_ok_n}/{total} 个商品达标" if zh else f"{top6k_ok_n}/{total} clear") if total else ("无样本" if zh else "No sample"),
            total > 0 and top6k_ok_n == total,
        ),
        (
            "商品标题清晰度（含品类/核心属性）" if zh else "Descriptive Product Titles",
            (f"{title_ok_n}/{total} 个商品清晰" if zh else f"{title_ok_n}/{total} clear") if total else ("无样本" if zh else "No sample"),
            total > 0 and title_ok_n == total,
        ),
        (
            "多变体专属图片映射" if zh else "Variant-Specific Image Mapping",
            ("已映射或单变体" if zh else "Mapped / single-variant") if var_img_ok else ("部分多变体未绑定独立图" if zh else "Some variants missing images"),
            var_img_ok,
        ),
        (
            "履约与退换货政策合规（Muse 下单前置条件）" if zh else "Fulfillment & Return Policy Compliance",
            ("4 大政策齐全且含具体天数" if zh else "All 4 policies verified with timelines") if policy_ok else ("政策缺失或未写明具体天数" if zh else "Policies missing or vague"),
            policy_ok,
        ),
    ]


def build_agent_handoff_prompt(
    base_url: str,
    checks: list[CheckItem],
    product_audits: list[ProductAudit],
    scorecard: AuditScorecard,
    prescriptions: list[Prescription],
    lang: str = "zh",
    site_ctx: SiteContext | None = None,
) -> str:
    """Build a three-track, tech-fingerprint-aware execution work order for a merchant's AI Agent."""
    domain = urlparse(base_url).netloc
    zh = lang == "zh"

    valid_prods = [p for p in product_audits if p.http_status == 200 and not p.waf_blocked]
    theme_str = (site_ctx.theme_name if site_ctx and site_ctx.theme_name else None) or ("未检出" if zh else "Unknown")
    curr_str = (site_ctx.currency if site_ctx and site_ctx.currency else None) or ("未检出" if zh else "Unknown")
    apps_str = (
        ", ".join(site_ctx.review_apps)
        if (site_ctx and site_ctx.review_apps)
        else ("未检出明显评论插件脚本" if zh else "None detected in static HTML")
    )
    pay_str = (
        ", ".join(site_ctx.payment_methods)
        if (site_ctx and site_ctx.payment_methods)
        else ("未检出" if zh else "None detected")
    )
    ret_str = (
        (f"{site_ctx.return_days_extracted} 天" if zh else f"{site_ctx.return_days_extracted} days")
        if (site_ctx and site_ctx.return_days_extracted)
        else ("未自动提取" if zh else "Not extracted")
    )

    existing_fields: list[str] = []
    missing_fields: list[str] = []
    if valid_prods and valid_prods[0].jsonld_found:
        existing_fields = [k for k, ok in valid_prods[0].jsonld_fields.items() if ok]
        missing_fields = [k for k, ok in valid_prods[0].jsonld_fields.items() if not ok]

    track_a = [p for p in prescriptions if p.track == "A"]
    track_b = [p for p in prescriptions if p.track == "B"]

    problem_prods = []
    for pa in product_audits[:8]:
        issues = []
        if pa.waf_blocked:
            issues.append("WAF blocked")
        elif pa.http_status != 200:
            issues.append(f"HTTP {pa.http_status}")
        else:
            if not pa.jsonld_found:
                issues.append("无 Product JSON-LD" if zh else "missing Product JSON-LD")
            elif pa.jsonld_fields:
                mf = [k for k, ok in pa.jsonld_fields.items() if not ok]
                if mf:
                    issues.append((f"JSON-LD缺: {', '.join(mf)}" if zh else f"missing JSON-LD: {', '.join(mf)}"))
            if pa.price_mismatch:
                issues.append("价格不一致" if zh else "price mismatch")
            if pa.spec_image_traps:
                issues.append(
                    f"疑似参数图: {', '.join(pa.spec_image_traps[:2])}"
                    if zh
                    else f"suspected spec images: {', '.join(pa.spec_image_traps[:2])}"
                )
            if pa.image_count > 0 and pa.missing_alt_count > 0:
                samples = f" ({', '.join(pa.missing_alt_samples[:2])})" if pa.missing_alt_samples else ""
                issues.append(
                    f"{pa.missing_alt_count}/{pa.image_count}图缺alt{samples}"
                    if zh
                    else f"{pa.missing_alt_count}/{pa.image_count} imgs missing alt{samples}"
                )
            if pa.dirty_url_handle:
                issues.append("URL含编码脏字符" if zh else "dirty URL handle")
            if not pa.has_faq:
                issues.append("无FAQ" if zh else "no FAQ")
            if not pa.has_static_reviews:
                issues.append("静态HTML无评论" if zh else "no static reviews")
        if issues:
            problem_prods.append(f"  - {pa.title} ({pa.url}): " + "; ".join(issues))

    if zh:
        lines = [
            f"你现在是独立站 `{domain}`（{base_url}）的 Shopify 技术与 AI 导购优化工程师（重点针对 **Meta Muse 购物 Agent** 及 ChatGPT Shopping / Perplexity / Google AI Mode）。",
            f"该站点刚完成静态 AI 导购可读性体检，当前得分 **{scorecard.total_score}/100（等级 {scorecard.grade}）**。",
            "请严格按照以下**站点技术指纹**与**三轨制工单**协助我落地改造：一方面修复静态抓取/JSON-LD/评论盲区，另一方面针对 **Meta Muse 选购策略**（Shopify Catalog 同步、描述前 6,000 字符硬参数与包装清单、标准类目与 Metafield 映射、变体专属图、Shop Pay 聊天内一键结账）做专项优化。",
            "",
            "### 一、站点技术指纹（静态实测事实，请勿猜测）",
            f"- **主题**：`{theme_str}` | **主币种**：`{curr_str}`（严禁在代码中硬编码错误币种）",
            f"- **检出的评论插件**：`{apps_str}` | **快捷支付信号**：`{pay_str}`",
            f"- **政策页提取的退货窗口**：`{ret_str}`",
            f"- **现有商品 JSON-LD 骨架**：已有字段 `{', '.join(existing_fields) or '无'}`；缺失字段 `{', '.join(missing_fields) or '无'}`",
        ]
        if problem_prods:
            lines.extend(["", "### 二、抽样商品页问题定位"])
            lines.extend(problem_prods)

        lines.extend(["", "### 三、Track A — Shopify 主题代码改造（由 Coding Agent 执行）"])
        lines.append("- **强制前置检查**：修改 JSON-LD 前，先在主题仓库执行 `grep -rn \"application/ld+json\" sections/ snippets/ layout/`，**必须在现有 Product Schema 内增量 Patch，严禁新建重复的 Product JSON-LD**。")
        if track_a:
            for idx, p in enumerate(track_a, 1):
                lines.append(f"{idx}. **[{p.priority}] {p.title_zh}** — {p.action_zh}")
        else:
            lines.append("- 当前无 P0/P1 级主题代码硬伤。")

        lines.extend(["", "### 四、Track B — Shopify Admin / 插件后台配置（给商家 5 分钟点鼠标）"])
        if track_b:
            for idx, p in enumerate(track_b, 1):
                lines.append(f"{idx}. **[{p.priority}] {p.title_zh}** — {p.action_zh}")
        else:
            lines.append("- 当前无后台配置阻塞项。")

        lines.extend(
            [
                "",
                "### 五、Track C — 缺失事实确认表（防编造强制卡点）",
                "**你的第一步只能输出“涉及修改的 `.liquid` 文件清单 + 下表待确认项”，在我填完真实数据前，禁止直接写占位符假数据上线：**",
                "| 字段 | 当前已知 | 请商家确认真实值 |",
                "| :--- | :--- | :--- |",
                f"| 默认结算币种 | {curr_str} | （确认是否一致） |",
                f"| 退换货天数 | {ret_str} | （如：30 天） |",
                "| 运费金额 & 包邮门槛 | 需确认 | （如：满 50 包邮，否则 5.99） |",
                "| 处理时间 & 物流天数 | 需确认 | （如：1-2 工作日发货，3-5 天送达） |",
                "| 官方社媒/Trustpilot 链接 | " + (", ".join(site_ctx.footer_social_links[:3]) if site_ctx and site_ctx.footer_social_links else "需提供") + " | （确认写入 Organization.sameAs） |",
                "",
                "### 六、分步执行与量化验收标准",
                "1. **Step 1**：盘点主题代码中的现有 Schema 位置，并向我确认 Track C 真实数据。",
                "2. **Step 2**：输出最小化 `git diff` 代码补丁（不破坏现有视觉设计），同时给出 Track B 的后台勾选步骤。",
                f"3. **Step 3**：上线后重新运行 `python audit.py {base_url}`，验收目标：**总分 >= 85/100（等级 A）、0 个 P0 阻塞项、抽样商品 100% 具备 shippingDetails / hasMerchantReturnPolicy / 静态评分**。",
            ]
        )
        return "\n".join(lines)

    # English three-track handoff prompt
    lines = [
        f"You are the Shopify engineer and AI-commerce specialist for `{domain}` ({base_url}), optimizing specifically for **Meta Muse shopping agents** as well as ChatGPT Shopping, Perplexity, and Google AI Mode.",
        f"This store just completed a static AI shopping-agent audit and scored **{scorecard.total_score}/100 (Grade {scorecard.grade})**.",
        "Execute the three-track work order below using the verified tech fingerprint. Prioritize both static HTML/JSON-LD fixes and **Meta Muse selection strategy** (Shopify Catalog sync, clear specs/box contents within the first 6,000 description characters, Shopify Standard Categories & Metafield mapping, variant-specific images, and Shop Pay in-chat checkout).",
        "",
        "### 1. Verified Tech Fingerprint (Do Not Guess)",
        f"- **Theme**: `{theme_str}` | **Store Currency**: `{curr_str}` (never hardcode the wrong currency)",
        f"- **Detected Review Apps**: `{apps_str}` | **Express Checkout Signals**: `{pay_str}`",
        f"- **Extracted Return Window**: `{ret_str}`",
        f"- **Existing Product JSON-LD**: present=`{', '.join(existing_fields) or 'None'}`; missing=`{', '.join(missing_fields) or 'None'}`",
    ]
    if problem_prods:
        lines.extend(["", "### 2. Sampled Product Issues"])
        lines.extend(problem_prods)

    lines.extend(["", "### 3. Track A — Theme Code Patches (Coding Agent)"])
    lines.append("- **Mandatory pre-check**: Run `grep -rn \"application/ld+json\" sections/ snippets/ layout/` first. **Patch existing Product JSON-LD in place; never emit duplicate Product scripts.**")
    if track_a:
        for idx, p in enumerate(track_a, 1):
            lines.append(f"{idx}. **[{p.priority}] {p.title_en}** — {p.action_en}")
    else:
        lines.append("- No critical theme code blockers detected.")

    lines.extend(["", "### 4. Track B — Shopify Admin & App Settings (Merchant Checklist)"])
    if track_b:
        for idx, p in enumerate(track_b, 1):
            lines.append(f"{idx}. **[{p.priority}] {p.title_en}** — {p.action_en}")
    else:
        lines.append("- No Admin configuration blockers detected.")

    lines.extend(
        [
            "",
            "### 5. Track C — Missing Facts Confirmation Table (Anti-Hallucination Gate)",
            "**In Step 1, ONLY list the target `.liquid` files and ask me to confirm the table below. Do NOT invent placeholder rates or policies:**",
            "| Fact | Detected | Merchant Confirmation |",
            "| :--- | :--- | :--- |",
            f"| Store Currency | {curr_str} | Confirm |",
            f"| Return Window | {ret_str} | e.g., 30 days |",
            "| Shipping Rate & Free Threshold | Unknown | e.g., Free over $50 |",
            "| Handling & Transit Days | Unknown | e.g., 1-2d handling, 3-5d transit |",
            "",
            "### 6. Execution & Acceptance Criteria",
            "1. **Step 1**: Locate existing Schema files and confirm Track C facts with me.",
            "2. **Step 2**: Provide minimal `git diff` patches preserving storefront visual design + Track B steps.",
            f"3. **Step 3**: Re-run `python audit.py {base_url} --lang en`; target **Score >= 85/100 (Grade A)** and **0 P0 blockers**.",
        ]
    )
    return "\n".join(lines)


def _format_product_md_row(pa: ProductAudit) -> str:
    if pa.waf_blocked:
        missing_str = "WAF Blocked"
    elif not pa.jsonld_found:
        missing_str = "No Product JSON-LD"
    else:
        missing_fields = [k for k, ok in pa.jsonld_fields.items() if not ok]
        missing_str = ", ".join(missing_fields) if missing_fields else "None"

    spec_faq = f"{'Y' if (pa.has_table or pa.has_details) else 'N'} / {'Y' if pa.has_faq else 'N'}"
    rev_str = (
        f"Yes ({pa.rating_value or '-'}★/{pa.review_count or '-'})"
        if pa.has_static_reviews
        else "No"
    )
    flags = _get_product_flags(pa)
    flag_str = ", ".join(lbl for lbl, _cls in flags)

    title_safe = _escape_md_cell(pa.title)[:42]
    return (
        f"| [{title_safe}]({pa.url}) | {pa.http_status or 'ERR'} | "
        f"{'Yes' if pa.jsonld_found else 'No'} | {_escape_md_cell(missing_str)} | "
        f"{pa.word_count} | {pa.image_count} ({pa.missing_alt_count}) | "
        f"{spec_faq} | {rev_str} | {flag_str} |"
    )


def _get_product_flags(pa: ProductAudit) -> list[tuple[str, str]]:
    """Unified flag computation shared 100% identically between Markdown and HTML reports."""
    flags: list[tuple[str, str]] = []
    if pa.waf_blocked:
        flags.append(("WAF BLOCKED", "fail"))
    if pa.robots_blocked_meta:
        flags.append(("NOINDEX/NOAI", "fail"))
    if pa.price_mismatch:
        flags.append(("PRICE MISMATCH", "fail"))
    if pa.jsonld_broken_blocks > 0:
        flags.append(("BROKEN JSON-LD", "fail"))
    if pa.currency_mismatch_suspected:
        flags.append(("MULTI-CURRENCY", "warn"))
    if pa.image_heavy_flag:
        flags.append(("IMAGE-HEAVY", "warn"))
    if pa.spec_image_traps:
        flags.append(("SPEC IN IMAGE", "warn"))
    if pa.image_count > 0 and pa.missing_alt_count > 0:
        flags.append(("MISSING ALT", "warn"))
    if pa.dirty_url_handle:
        flags.append(("DIRTY URL", "warn"))
    if not pa.has_static_reviews and pa.http_status == 200 and not pa.waf_blocked:
        flags.append(("NO STATIC REVIEWS", "info"))
    if not flags:
        flags.append(("OK", "pass"))
    return flags


def render_markdown_report(
    base_url: str,
    checks: list[CheckItem],
    product_audits: list[ProductAudit],
    scorecard: AuditScorecard,
    lang: str = "zh",
    site_ctx: SiteContext | None = None,
) -> str:
    now_str = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    domain = urlparse(base_url).netloc
    zh = lang == "zh"
    verdict = GRADE_VERDICTS[scorecard.grade]["zh" if zh else "en"]
    prescriptions = collect_prescriptions(checks, product_audits, site_ctx=site_ctx, base_url=base_url)
    flagship_pa, agent_view_rows = _build_agent_view_rows(product_audits, site_ctx, lang=lang)
    muse_rows = _build_muse_readiness_rows(checks, product_audits, site_ctx, lang=lang)
    handoff_zh = build_agent_handoff_prompt(
        base_url, checks, product_audits, scorecard, prescriptions, lang="zh", site_ctx=site_ctx
    )
    handoff_en = build_agent_handoff_prompt(
        base_url, checks, product_audits, scorecard, prescriptions, lang="en", site_ctx=site_ctx
    )

    if zh:
        lines = [
            f"# Shopify 独立站 AI 导购可读性诊断书：`{domain}`",
            "",
            f"- **独立站地址**：{base_url}",
            f"- **体检时间**：{now_str}",
            f"- **综合健康分**：**{scorecard.total_score} / 100（等级 {scorecard.grade}）**",
            f"- **单项统计**：{scorecard.pass_count} 通过 / {scorecard.warn_count} 警告 / {scorecard.fail_count} 严重问题",
            f"- **核心诊断结论**：{verdict}",
            "- **检测边界**：纯静态 HTTP 确定性检测（不执行前端 JS、不绕过 WAF、不调用付费 LLM）。",
            "",
            "## 1. 五维体检评分总览",
            "",
            "| 体检维度 | 得分 | 状态 | 评估重点 |",
            "| :--- | :---: | :---: | :--- |",
        ]
        for d in scorecard.dimensions:
            lines.append(f"| **{d.name_zh}** | {d.score} / {d.max_score} | **{d.status}** | {d.summary_zh} |")

        if flagship_pa and agent_view_rows:
            lines.extend(
                [
                    "",
                    f"## 2. AI 导购视角模拟（主推商品：`{_escape_md_cell(flagship_pa.title)}`）",
                    "",
                    "> 下表还原了 ChatGPT / Perplexity 静态爬虫抓取你主推商品页后，**实际能读到的商品卡片**：",
                    "",
                    "| 导购决策字段 | AI 当前读到的内容 | 状态 |",
                    "| :--- | :--- | :---: |",
                ]
            )
            for label, val, ok in agent_view_rows:
                lines.append(f"| {label} | {_escape_md_cell(val)} | {'**可见**' if ok else '**盲区**'} |")

        lines.extend(
            [
                "",
                "## 2.5 Meta Muse 购物 Agent 专项适配评估",
                "",
                "| Muse 选购核心指标 | 当前检测结果 | 状态 |",
                "| :--- | :--- | :---: |",
            ]
        )
        for label, val, ok in muse_rows:
            lines.append(f"| {label} | {_escape_md_cell(val)} | {'**就绪**' if ok else '**待优化**'} |")

        lines.extend(
            [
                "",
                "## 3. 站点级基础设施与品牌实体检测",
                "",
                "| 分类 | 检测项 | 状态 | 详情 |",
                "| :--- | :--- | :---: | :--- |",
            ]
        )
        for c in checks:
            lines.append(f"| {c.category} | {c.name} | **{c.status}** | {_escape_md_cell(c.detail)} |")

        lines.extend(["", "## 4. 抽样商品页深度诊断（结构化数据 & 图文陷阱 & 信任信号）", ""])
        if not product_audits:
            lines.append("未抽样到商品页。若店铺关闭了 `/products.json` 且无 `/sitemap.xml`，请使用 `--product-url <商品链接>` 指定主推商品。")
        else:
            lines.extend(
                [
                    "| 商品 | HTTP | JSON-LD | 缺失的关键 Schema 字段 | 正文字数 | 图数 (缺Alt) | 规格表/FAQ | 静态评论 | 风险标记 |",
                    "| :--- | :---: | :---: | :--- | :---: | :---: | :---: | :---: | :---: |",
                ]
            )
            for pa in product_audits:
                lines.append(_format_product_md_row(pa))

        lines.extend(["", "## 5. Agent 时代改造处方（按优先级排序，可直接照抄落地）", ""])
        if not prescriptions:
            lines.append("- 未在抽样页面发现明显的静态层硬伤。")
        else:
            for idx, p in enumerate(prescriptions, 1):
                track_label = "主题代码" if p.track == "A" else "后台配置"
                lines.extend(
                    [
                        f"### [{p.priority} · {track_label}] {idx}. {p.title_zh}",
                        f"- **检测到的问题**：{p.symptom_zh}",
                        f"- **为什么 AI 导购会因此跳过你**：{p.why_zh}",
                        f"- **具体改造方案**：{p.action_zh}",
                    ]
                )
                if p.code_snippet:
                    lines.extend(["", f"```{p.code_lang}", p.code_snippet, "```"])
                lines.append("")

        lines.extend(
            [
                "## 6. 一键发给商家 AI Agent 的三轨制落地工单（中英双语版，直接复制粘贴）",
                "",
                "> 以下同时提供**中文版**与**英文版**两套 AI 落地提示词（均已融入 Meta Muse 选购策略与本店技术指纹），按团队或 Agent 习惯直接复制其一发送给 Cursor / Claude Code / Antigravity / 独立站运营 Agent 即可开工。",
                "",
                "### 6.1 中文版 AI 落地提示词",
                "",
                "```markdown",
                handoff_zh,
                "```",
                "",
                "### 6.2 English AI Agent Handoff Prompt",
                "",
                "```markdown",
                handoff_en,
                "```",
                "",
                "## 7. 静态检测覆盖不到的 3 件事（建议人工复核）",
                "",
                "- **真实 AI 导购推荐位实测**：用目标市场 IP 打开无痕模式，在 ChatGPT / Perplexity 输入 10-15 个真实买家选品问题，看 AI 推荐了哪些竞品、引用了哪些评测站。",
                "- **Agent 结账摩擦力**：检查是否开启游客结账（Guest Checkout）、Shop Pay / Stripe Link，以及加购/结账环节是否对自动化购物 Agent 弹 CAPTCHA。",
                "- **站外口碑与信任源**：核查 Trustpilot、Reddit、YouTube 评测中品牌名与核心型号的评价覆盖度。",
                "",
            ]
        )
        return "\n".join(lines)

    # English report
    lines = [
        f"# Shopify AI-Readiness Diagnostic Report: `{domain}`",
        "",
        f"- **Store URL**: {base_url}",
        f"- **Generated**: {now_str}",
        f"- **Overall Score**: **{scorecard.total_score} / 100 (Grade {scorecard.grade})**",
        f"- **Scorecard**: {scorecard.pass_count} PASS / {scorecard.warn_count} WARN / {scorecard.fail_count} FAIL",
        f"- **Executive Verdict**: {verdict}",
        "- **Scope**: Deterministic static HTTP checks only (no JavaScript execution, no headless browser, no LLM calls).",
        "",
        "## 1. Five-Dimension Health Breakdown",
        "",
        "| Dimension | Score | Status | Focus |",
        "| :--- | :---: | :---: | :--- |",
    ]
    for d in scorecard.dimensions:
        lines.append(f"| **{d.name_en}** | {d.score} / {d.max_score} | **{d.status}** | {d.summary_en} |")

    if flagship_pa and agent_view_rows:
        lines.extend(
            [
                "",
                f"## 2. Agent View Simulation (Flagship Product: `{_escape_md_cell(flagship_pa.title)}`)",
                "",
                "| Shopping Decision Field | What Static AI Agents Actually See | Status |",
                "| :--- | :--- | :---: |",
            ]
        )
        for label, val, ok in agent_view_rows:
            lines.append(f"| {label} | {_escape_md_cell(val)} | {'**Visible**' if ok else '**Blind Spot**'} |")

    lines.extend(
        [
            "",
            "## 2.5 Meta Muse Shopping-Agent Readiness",
            "",
            "| Meta Muse Selection Signal | Current Finding | Status |",
            "| :--- | :--- | :---: |",
        ]
    )
    for label, val, ok in muse_rows:
        lines.append(f"| {label} | {_escape_md_cell(val)} | {'**Ready**' if ok else '**Needs Work**'} |")

    lines.extend(
        [
            "",
            "## 3. Site-Level Infrastructure & Brand Entity Checks",
            "",
            "| Category | Check | Status | Details |",
            "| :--- | :--- | :---: | :--- |",
        ]
    )
    for c in checks:
        lines.append(f"| {c.category} | {c.name} | **{c.status}** | {_escape_md_cell(c.detail)} |")

    lines.extend(["", "## 4. Sampled Product Page Audit (Schema, Spec Readability & Trust)", ""])
    if not product_audits:
        lines.append("No product pages were audited. Re-run with `--product-url <url>`.")
    else:
        lines.extend(
            [
                "| Product | HTTP | JSON-LD | Missing Key Schema Fields | Words | Images (No Alt) | Specs/FAQ | Static Reviews | Flags |",
                "| :--- | :---: | :---: | :--- | :---: | :---: | :---: | :---: | :---: |",
            ]
        )
        for pa in product_audits:
            lines.append(_format_product_md_row(pa))

    lines.extend(["", "## 5. Actionable Agent-Era Remediation Plan (Prioritized)", ""])
    if not prescriptions:
        lines.append("- No critical static-layer defects detected on the sampled pages.")
    else:
        for idx, p in enumerate(prescriptions, 1):
            track_label = "Theme Code" if p.track == "A" else "Admin/App"
            lines.extend(
                [
                    f"### [{p.priority} · {track_label}] {idx}. {p.title_en}",
                    f"- **Symptom**: {p.symptom_en}",
                    f"- **Why Shopping Agents Care**: {p.why_en}",
                    f"- **How to Fix**: {p.action_en}",
                ]
            )
            if p.code_snippet:
                lines.extend(["", f"```{p.code_lang}", p.code_snippet, "```"])
            lines.append("")

    lines.extend(
        [
            "## 6. Three-Track Work Order Prompts for Your AI Agent (Bilingual: EN + ZH)",
            "",
            "### 6.1 English AI Agent Handoff Prompt",
            "",
            "```markdown",
            handoff_en,
            "```",
            "",
            "### 6.2 中文版 AI 落地提示词",
            "",
            "```markdown",
            handoff_zh,
            "```",
            "",
            "## 7. What This Static Audit Cannot Check (Manual Verification Needed)",
            "",
            "- **Live AI Recommendations**: Test 10-15 real buyer prompts in ChatGPT and Perplexity (incognito, target-market IP).",
            "- **Agentic Checkout Friction**: Verify guest checkout, Shop Pay, and CAPTCHA behavior.",
            "- **Third-Party Reputation**: Check Trustpilot, Reddit, and YouTube review coverage manually.",
            "",
        ]
    )
    return "\n".join(lines)


def render_comparison_markdown(results: list[dict[str, Any]], lang: str = "zh") -> str:
    """Render a multi-store competitor comparison leaderboard in Markdown."""
    zh = lang == "zh"
    sorted_res = sorted(results, key=lambda r: r["scorecard"].total_score, reverse=True)
    lines = [
        "# Shopify AI 导购可读性横向对比榜单" if zh else "# Shopify AI-Readiness Competitor Comparison",
        "",
        "| 排名 | 独立站 | 总分 | 等级 | 入口(20) | 结构化(25) | 可读性(25) | 信任(20) | 元数据(10) |"
        if zh
        else "| Rank | Store | Score | Grade | Crawl(20) | Schema(25) | Readability(25) | Trust(20) | Meta(10) |",
        "| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for idx, r in enumerate(sorted_res, 1):
        sc = r["scorecard"]
        dom = urlparse(r["base_url"]).netloc
        dmap = {d.key: d.score for d in sc.dimensions}
        lines.append(
            f"| #{idx} | [{dom}]({r['base_url']}) | **{sc.total_score}** | **{sc.grade}** | "
            f"{dmap.get('crawl_access', 0)} | {dmap.get('structured_data', 0)} | "
            f"{dmap.get('content_readability', 0)} | {dmap.get('decision_trust', 0)} | "
            f"{dmap.get('meta_hygiene', 0)} |"
        )
    lines.append("")
    return "\n".join(lines)


def render_html_report(
    base_url: str,
    checks: list[CheckItem],
    product_audits: list[ProductAudit],
    scorecard: AuditScorecard,
    lang: str = "zh",
    site_ctx: SiteContext | None = None,
) -> str:
    """Render a self-contained, printable HTML diagnostic report with Agent View & Copy fallback."""
    now_str = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    domain = urlparse(base_url).netloc
    zh = lang == "zh"
    verdict = GRADE_VERDICTS[scorecard.grade]["zh" if zh else "en"]
    prescriptions = collect_prescriptions(checks, product_audits, site_ctx=site_ctx, base_url=base_url)
    flagship_pa, agent_view_rows = _build_agent_view_rows(product_audits, site_ctx, lang=lang)
    muse_rows = _build_muse_readiness_rows(checks, product_audits, site_ctx, lang=lang)
    handoff_zh = build_agent_handoff_prompt(
        base_url, checks, product_audits, scorecard, prescriptions, lang="zh", site_ctx=site_ctx
    )
    handoff_en = build_agent_handoff_prompt(
        base_url, checks, product_audits, scorecard, prescriptions, lang="en", site_ctx=site_ctx
    )

    e = html_lib.escape
    grade_colors = {"A": "#16a34a", "B": "#2563eb", "C": "#d97706", "D": "#dc2626"}
    accent = grade_colors.get(scorecard.grade, "#2563eb")
    circumference = 2 * 3.14159 * 52
    dash_offset = circumference * (1 - scorecard.total_score / 100.0)

    def badge(status: str) -> str:
        return f'<span class="badge badge-{status.lower()}">{e(status)}</span>'

    dim_html = []
    for d in scorecard.dimensions:
        pct = round((d.score / d.max_score) * 100) if d.max_score else 0
        bar_color = "#16a34a" if d.status == "PASS" else ("#d97706" if d.status == "WARN" else "#dc2626")
        name = d.name_zh if zh else d.name_en
        desc = d.summary_zh if zh else d.summary_en
        dim_html.append(
            f'<div class="dim-card">'
            f'<div class="dim-head"><span>{e(name)}</span><span>{d.score} / {d.max_score}</span></div>'
            f'<div class="progress-track"><div class="progress-fill" style="width:{pct}%;background:{bar_color}"></div></div>'
            f'<div class="dim-desc">{e(desc)}</div></div>'
        )

    # Agent View Simulator Card
    agent_view_html = ""
    if flagship_pa and agent_view_rows:
        av_rows_html = []
        for label, val, ok in agent_view_rows:
            cls = "av-ok" if ok else "av-miss"
            av_rows_html.append(
                f'<div class="av-row"><span class="av-k">{e(label)}</span>'
                f'<span class="av-v {cls}">{e(val)}</span></div>'
            )
        agent_view_html = f"""
        <h2>{'2. AI 导购视角模拟（主推商品卡片实况）' if zh else '2. Agent View Simulator (What AI Sees)'}</h2>
        <div class="av-card">
          <div class="av-header">
            <span>{'AGENT VIEW · 静态爬虫读到的' if zh else 'AGENT VIEW · Static crawler view of'}: <strong>{e(flagship_pa.title)}</strong></span>
            <a href="{e(flagship_pa.url)}" target="_blank" rel="noopener">{'查看原商品页 ↗' if zh else 'Open Product ↗'}</a>
          </div>
          <div class="av-grid">{''.join(av_rows_html)}</div>
        </div>
        """

    # Meta Muse Shopping-Agent Readiness Card
    muse_rows_html = []
    for label, val, ok in muse_rows:
        cls = "av-ok" if ok else "av-miss"
        muse_rows_html.append(
            f'<div class="av-row"><span class="av-k">{e(label)}</span>'
            f'<span class="av-v {cls}">{e(val)}</span></div>'
        )
    muse_card_html = f"""
    <h2>{'2.5 Meta Muse 购物 Agent 专项适配评估' if zh else '2.5 Meta Muse Shopping-Agent Readiness'}</h2>
    <div class="av-card">
      <div class="av-header">
        <span>{'MUSE CHECK · 针对 Meta Muse 购物者与选购策略（Shopify Catalog + Shop Pay + 前 6,000 字符硬参数）' if zh else 'MUSE CHECK · Meta Muse Selection Strategy (Shopify Catalog + Shop Pay + Top 6,000 Chars)'}</span>
      </div>
      <div class="av-grid">{''.join(muse_rows_html)}</div>
    </div>
    """

    site_rows = [
        f"<tr><td>{e(c.category)}</td><td><code>{e(c.name)}</code></td>"
        f"<td>{badge(c.status)}</td><td>{e(c.detail)}</td></tr>"
        for c in checks
    ]

    prod_rows = []
    for pa in product_audits:
        if pa.waf_blocked:
            missing_str = "WAF Blocked"
        elif not pa.jsonld_found:
            missing_str = "No Product JSON-LD"
        else:
            mf = [k for k, ok in pa.jsonld_fields.items() if not ok]
            missing_str = ", ".join(mf) if mf else ("无" if zh else "None")

        flags_html = " ".join(
            f'<span class="flag flag-{cls}">{e(lbl)}</span>' for lbl, cls in _get_product_flags(pa)
        )
        spec_faq = f"{'✓' if (pa.has_table or pa.has_details) else '✗'} / {'✓' if pa.has_faq else '✗'}"
        rev_str = f"✓ ({pa.rating_value or '-'}★)" if pa.has_static_reviews else "✗"
        prod_rows.append(
            f"<tr>"
            f'<td><a href="{e(pa.url)}" target="_blank" rel="noopener">{e(pa.title[:48])}</a></td>'
            f"<td>{e(str(pa.http_status or 'ERR'))}</td>"
            f"<td>{'✓' if pa.jsonld_found else '✗'}</td>"
            f'<td class="small-cell">{e(missing_str)}</td>'
            f"<td>{pa.word_count}</td>"
            f"<td>{pa.image_count} ({pa.missing_alt_count})</td>"
            f"<td>{spec_faq}</td>"
            f"<td>{rev_str}</td>"
            f"<td>{flags_html}</td>"
            f"</tr>"
        )

    rx_html = []
    for idx, p in enumerate(prescriptions, 1):
        title = p.title_zh if zh else p.title_en
        symptom = p.symptom_zh if zh else p.symptom_en
        why = p.why_zh if zh else p.why_en
        action = p.action_zh if zh else p.action_en
        track_badge = (
            ("Track A · 主题代码" if p.track == "A" else "Track B · 后台配置")
            if zh
            else ("Track A · Theme Code" if p.track == "A" else "Track B · Admin/App")
        )
        code_block = ""
        if p.code_snippet:
            code_label = "展开可复制的改造代码模板" if zh else "Show Copy-Paste Code Template"
            code_block = (
                f'<details class="code-box"><summary>{code_label}</summary>'
                f"<pre><code>{e(p.code_snippet)}</code></pre></details>"
            )
        p_cls = p.priority.lower()
        rx_html.append(
            f"""
            <div class="rx-card rx-{p_cls}">
              <div class="rx-head">
                <span class="prio prio-{p_cls}">{e(p.priority)}</span>
                <span class="track-pill">{e(track_badge)}</span>
                <h3>{idx}. {e(title)}</h3>
              </div>
              <p><strong>{'检测到的问题' if zh else 'Symptom'}：</strong>{e(symptom)}</p>
              <p><strong>{'为什么 AI 导购会在意' if zh else 'Why Shopping Agents Care'}：</strong>{e(why)}</p>
              <p><strong>{'具体改造方案' if zh else 'How to Fix'}：</strong>{e(action)}</p>
              {code_block}
            </div>
            """
        )

    if not rx_html:
        rx_html.append(
            f'<div class="rx-card"><p>{"未在抽样页面发现明显的静态层硬伤。" if zh else "No critical static-layer defects detected."}</p></div>'
        )

    title_text = (
        f"Shopify AI 导购可读性诊断书 — {domain}"
        if zh
        else f"Shopify AI-Readiness Diagnostic Report — {domain}"
    )

    return f"""<!DOCTYPE html>
<html lang="{'zh-CN' if zh else 'en'}">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{e(title_text)}</title>
<style>
  :root {{
    --bg: #f8fafc; --card: #ffffff; --text: #0f172a; --muted: #475569;
    --border: #e2e8f0; --accent: {accent};
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    background: var(--bg); color: var(--text); line-height: 1.6;
  }}
  .container {{ max-width: 1100px; margin: 0 auto; padding: 32px 20px 64px; }}
  .hero {{
    background: var(--card); border: 1px solid var(--border); border-radius: 16px;
    padding: 28px 32px; display: flex; flex-wrap: wrap; gap: 28px; align-items: center;
    box-shadow: 0 4px 16px rgba(15, 23, 42, 0.04);
  }}
  .gauge-wrap {{ position: relative; width: 132px; height: 132px; flex-shrink: 0; }}
  .gauge-text {{ position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; }}
  .gauge-score {{ font-size: 32px; font-weight: 800; color: var(--accent); line-height: 1; }}
  .gauge-grade {{ font-size: 13px; font-weight: 700; color: var(--muted); margin-top: 4px; }}
  .hero-info {{ flex: 1; min-width: 260px; }}
  .hero-info h1 {{ margin: 0 0 8px; font-size: 23px; }}
  .meta-line {{ color: var(--muted); font-size: 13px; margin-bottom: 12px; }}
  .verdict {{ background: #f1f5f9; border-left: 4px solid var(--accent); padding: 10px 14px; border-radius: 6px; font-size: 14px; margin: 0; }}
  h2 {{ margin: 34px 0 14px; font-size: 19px; border-bottom: 2px solid var(--border); padding-bottom: 6px; }}
  .dim-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 14px; }}
  .dim-card {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px; }}
  .dim-head {{ display: flex; justify-content: space-between; font-weight: 700; margin-bottom: 8px; font-size: 14px; }}
  .progress-track {{ height: 8px; background: #e2e8f0; border-radius: 99px; overflow: hidden; margin-bottom: 8px; }}
  .progress-fill {{ height: 100%; border-radius: 99px; }}
  .dim-desc {{ font-size: 12px; color: var(--muted); }}
  .av-card {{ background: var(--card); border: 1px solid var(--border); border-radius: 14px; overflow: hidden; }}
  .av-header {{ background: #0f172a; color: #f8fafc; padding: 12px 18px; display: flex; justify-content: space-between; align-items: center; font-size: 13px; flex-wrap: wrap; gap: 8px; }}
  .av-header a {{ color: #93c5fd; }}
  .av-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 1px; background: var(--border); }}
  .av-row {{ background: var(--card); padding: 10px 16px; display: flex; justify-content: space-between; gap: 12px; font-size: 13px; }}
  .av-k {{ color: var(--muted); font-weight: 600; white-space: nowrap; }}
  .av-ok {{ color: #166534; font-weight: 600; text-align: right; }}
  .av-miss {{ color: #dc2626; font-weight: 700; text-align: right; }}
  .table-wrap {{ overflow-x: auto; background: var(--card); border: 1px solid var(--border); border-radius: 12px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ padding: 10px 12px; border-bottom: 1px solid var(--border); text-align: left; vertical-align: top; }}
  th {{ background: #f8fafc; font-weight: 700; color: #334155; white-space: nowrap; }}
  tr:last-child td {{ border-bottom: none; }}
  .small-cell {{ max-width: 220px; font-size: 12px; color: var(--muted); }}
  a {{ color: #2563eb; text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}
  .badge, .flag, .prio, .track-pill {{
    display: inline-block; padding: 2px 8px; border-radius: 99px; font-size: 11px; font-weight: 700; white-space: nowrap;
  }}
  .badge-pass, .flag-pass {{ background: #dcfce7; color: #166534; }}
  .badge-warn, .flag-warn {{ background: #fef3c7; color: #92400e; }}
  .badge-fail, .flag-fail {{ background: #fee2e2; color: #991b1b; }}
  .badge-skip, .flag-info, .track-pill {{ background: #e2e8f0; color: #334155; }}
  .flag {{ margin: 1px 2px 1px 0; }}
  .rx-card {{
    background: var(--card); border: 1px solid var(--border); border-left: 5px solid #94a3b8;
    border-radius: 10px; padding: 16px 20px; margin-bottom: 14px;
  }}
  .rx-p0 {{ border-left-color: #dc2626; }}
  .rx-p1 {{ border-left-color: #d97706; }}
  .rx-p2 {{ border-left-color: #2563eb; }}
  .rx-head {{ display: flex; align-items: center; gap: 8px; margin-bottom: 8px; flex-wrap: wrap; }}
  .rx-head h3 {{ margin: 0; font-size: 16px; }}
  .prio-p0 {{ background: #fee2e2; color: #991b1b; }}
  .prio-p1 {{ background: #fef3c7; color: #92400e; }}
  .prio-p2 {{ background: #dbeafe; color: #1e40af; }}
  .rx-card p {{ margin: 6px 0; font-size: 14px; }}
  .code-box {{ margin-top: 10px; background: #0f172a; color: #e2e8f0; border-radius: 8px; padding: 10px 14px; }}
  .code-box summary {{ cursor: pointer; font-size: 13px; font-weight: 600; color: #93c5fd; }}
  .code-box pre {{ margin: 10px 0 0; overflow-x: auto; font-size: 12px; line-height: 1.5; }}
  .handoff-box {{ background: #0f172a; color: #e2e8f0; border-radius: 12px; padding: 18px 20px; border: 1px solid #334155; }}
  .handoff-bar {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 12px; flex-wrap: wrap; }}
  .handoff-hint {{ font-size: 13px; color: #94a3b8; }}
  .copy-btn {{ background: #2563eb; color: #fff; border: none; border-radius: 8px; padding: 8px 14px; font-size: 13px; font-weight: 600; cursor: pointer; }}
  .copy-btn:hover {{ background: #1d4ed8; }}
  .handoff-pre {{ margin: 0; white-space: pre-wrap; word-break: break-word; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12.5px; line-height: 1.55; max-height: 460px; overflow-y: auto; }}
  .footer {{ margin-top: 36px; font-size: 12px; color: var(--muted); text-align: center; }}
  @media print {{
    body {{ background: #fff; }}
    .container {{ padding: 0; }}
    .copy-btn {{ display: none; }}
    .handoff-pre {{ max-height: none; }}
    .hero, .dim-card, .rx-card, .av-card, .table-wrap {{ box-shadow: none; break-inside: avoid; }}
  }}
</style>
</head>
<body>
<div class="container">
  <section class="hero">
    <div class="gauge-wrap">
      <svg width="132" height="132" viewBox="0 0 132 132">
        <circle cx="66" cy="66" r="52" fill="none" stroke="#e2e8f0" stroke-width="12"/>
        <circle cx="66" cy="66" r="52" fill="none" stroke="{accent}" stroke-width="12"
                stroke-dasharray="{circumference:.1f}" stroke-dashoffset="{dash_offset:.1f}"
                stroke-linecap="round" transform="rotate(-90 66 66)"/>
      </svg>
      <div class="gauge-text">
        <div class="gauge-score">{scorecard.total_score}</div>
        <div class="gauge-grade">{'等级' if zh else 'Grade'} {e(scorecard.grade)}</div>
      </div>
    </div>
    <div class="hero-info">
      <h1>{e(title_text)}</h1>
      <div class="meta-line">
        {e(base_url)} &nbsp;|&nbsp; {e(now_str)} &nbsp;|&nbsp;
        PASS {scorecard.pass_count} / WARN {scorecard.warn_count} / FAIL {scorecard.fail_count}
      </div>
      <p class="verdict">{e(verdict)}</p>
    </div>
  </section>

  <h2>{'1. 五维体检评分总览' if zh else '1. Five-Dimension Health Breakdown'}</h2>
  <div class="dim-grid">{''.join(dim_html)}</div>

  {agent_view_html}

  {muse_card_html}

  <h2>{'3. 站点级基础设施与品牌实体检测' if zh else '3. Site-Level Infrastructure & Brand Entity'}</h2>
  <div class="table-wrap">
    <table>
      <thead><tr>
        <th>{'分类' if zh else 'Category'}</th>
        <th>{'检测项' if zh else 'Check'}</th>
        <th>{'状态' if zh else 'Status'}</th>
        <th>{'详情' if zh else 'Details'}</th>
      </tr></thead>
      <tbody>{''.join(site_rows)}</tbody>
    </table>
  </div>

  <h2>{'4. 抽样商品页深度诊断' if zh else '4. Sampled Product Page Audit'}</h2>
  <div class="table-wrap">
    <table>
      <thead><tr>
        <th>{'商品' if zh else 'Product'}</th>
        <th>HTTP</th>
        <th>JSON-LD</th>
        <th>{'缺失字段' if zh else 'Missing Fields'}</th>
        <th>{'字数' if zh else 'Words'}</th>
        <th>{'图数(缺Alt)' if zh else 'Imgs(NoAlt)'}</th>
        <th>{'规格/FAQ' if zh else 'Specs/FAQ'}</th>
        <th>{'静态评论' if zh else 'Reviews'}</th>
        <th>{'风险标记' if zh else 'Flags'}</th>
      </tr></thead>
      <tbody>{''.join(prod_rows) or f'<tr><td colspan="9">{"未抽样到商品页" if zh else "No products audited."}</td></tr>'}</tbody>
    </table>
  </div>

  <h2>{'5. Agent 时代改造处方（按优先级排序）' if zh else '5. Actionable Remediation Plan'}</h2>
  {''.join(rx_html)}

  <h2>{'6. 一键发给商家 AI Agent 的三轨制落地工单（中英双语版）' if zh else '6. Three-Track Work Order Prompts for Your AI Agent (Bilingual: EN + ZH)'}</h2>
  <div class="handoff-box" style="margin-bottom:16px;">
    <div class="handoff-bar">
      <span class="handoff-hint">中文版 AI 落地提示词（已融入 Meta Muse 选购策略与本店技术指纹，发给 Cursor / Claude Code / 运营 Agent 直接开工）</span>
      <button class="copy-btn" onclick="copyById('agent-handoff-zh', this, '已复制中文版 ✓')">一键复制中文提示词</button>
    </div>
    <pre id="agent-handoff-zh" class="handoff-pre">{e(handoff_zh)}</pre>
  </div>
  <div class="handoff-box">
    <div class="handoff-bar">
      <span class="handoff-hint">English AI Agent Handoff Prompt (Tailored for Meta Muse &amp; global shopping agents; paste into Cursor / Claude Code)</span>
      <button class="copy-btn" onclick="copyById('agent-handoff-en', this, 'Copied EN ✓')">Copy English Prompt</button>
    </div>
    <pre id="agent-handoff-en" class="handoff-pre">{e(handoff_en)}</pre>
  </div>

  <div class="footer">
    Generated by <strong>shopify-agent-audit</strong> · Deterministic static HTTP audit (no JS execution, no LLM calls).
  </div>
</div>
<script>
function copyById(elId, btn, doneLabel) {{
  var text = document.getElementById(elId).innerText;
  function markDone() {{
    var old = btn.innerText;
    btn.innerText = doneLabel;
    setTimeout(function() {{ btn.innerText = old; }}, 2000);
  }}
  if (navigator.clipboard && navigator.clipboard.writeText) {{
    navigator.clipboard.writeText(text).then(markDone, function() {{ fallbackCopy(text, markDone); }});
  }} else {{
    fallbackCopy(text, markDone);
  }}
}}
function fallbackCopy(text, cb) {{
  var ta = document.createElement('textarea');
  ta.value = text;
  ta.style.position = 'fixed';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  ta.select();
  try {{ document.execCommand('copy'); cb(); }} catch (e) {{}}
  document.body.removeChild(ta);
}}
</script>
</body>
</html>
"""

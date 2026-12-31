import json
import unittest
from unittest.mock import MagicMock

import audit


def _mock_response(
    status_code: int = 200,
    text: str = "",
    content_type: str = "text/html",
    url: str = "https://demo-store.example/",
    extra_headers: dict | None = None,
):
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text
    resp.url = url
    headers = {"Content-Type": content_type}
    if extra_headers:
        headers.update(extra_headers)
    resp.headers = headers
    resp.json.side_effect = lambda: json.loads(text)
    return resp


class TestRobotsParsing(unittest.TestCase):
    def test_specific_bot_disallow_overrides_wildcard(self):
        robots = """
        User-agent: *
        Allow: /

        User-agent: OAI-SearchBot
        Disallow: /
        """
        allowed_oai, _ = audit.is_path_allowed(robots, "OAI-SearchBot", "/")
        allowed_pplx, _ = audit.is_path_allowed(robots, "PerplexityBot", "/")
        self.assertFalse(allowed_oai)
        self.assertTrue(allowed_pplx)

    def test_wildcard_and_end_anchor_rules(self):
        robots = """
        User-agent: GPTBot
        Disallow: /*

        User-agent: ClaudeBot
        Disallow: /$

        User-agent: PerplexityBot
        Disallow: /products/
        """
        self.assertFalse(audit.is_path_allowed(robots, "GPTBot", "/")[0])
        self.assertFalse(audit.is_path_allowed(robots, "GPTBot", "/products/")[0])
        self.assertFalse(audit.is_path_allowed(robots, "ClaudeBot", "/")[0])
        self.assertTrue(audit.is_path_allowed(robots, "ClaudeBot", "/products/")[0])
        self.assertTrue(audit.is_path_allowed(robots, "PerplexityBot", "/")[0])
        self.assertFalse(audit.is_path_allowed(robots, "PerplexityBot", "/products/")[0])

    def test_allow_root_overrides_disallow_root_same_length(self):
        robots = """
        User-agent: PerplexityBot
        Disallow: /
        Allow: /
        """
        allowed, _ = audit.is_path_allowed(robots, "PerplexityBot", "/")
        self.assertTrue(allowed)

    def test_empty_disallow_means_allow(self):
        robots = """
        User-agent: *
        Disallow:
        """
        allowed, _ = audit.is_path_allowed(robots, "ClaudeBot", "/")
        self.assertTrue(allowed)


class TestJsonLdPricesAndContent(unittest.TestCase):
    def test_multiple_product_nodes_selects_matching_product_and_offer_ids(self):
        html = """
        <html><head>
        <script type="application/ld+json">
        {"@type": "Product", "name": "Recommended Accessory", "offers": {"@type": "Offer", "price": "19.00"}}
        </script>
        <script type="application/ld+json">
        {
          "@context": "https://schema.org",
          "@graph": [
            {"@type": "Organization", "name": "Demo"},
            {
              "@type": "Product",
              "name": "Trail Tent 2P",
              "description": "Ultralight 2-person tent.",
              "brand": {"@type": "Brand", "name": "AlpineGear"},
              "aggregateRating": {"@type": "AggregateRating", "ratingValue": "4.8", "reviewCount": "124"},
              "offers": {
                "@type": "Offer",
                "sku": "TT-2P",
                "gtin13": "0123456789012",
                "price": "199,00",
                "priceCurrency": "EUR",
                "availability": "https://schema.org/InStock",
                "shippingDetails": {"@type": "OfferShippingDetails"},
                "hasMerchantReturnPolicy": {"@type": "MerchantReturnPolicy"}
              }
            }
          ]
        }
        </script>
        </head><body><main><details><summary>Specs</summary><table><tr><td>Weight</td><td>1.2kg</td></tr></table></details></main></body></html>
        """
        found, fields, prices, meta = audit.parse_product_jsonld_extended(
            html, expected_title="Trail Tent 2P"
        )
        self.assertTrue(found)
        self.assertEqual(prices, ["199,00"])
        self.assertEqual(meta["currencies"], ["EUR"])
        self.assertTrue(meta["has_reviews"])
        self.assertAlmostEqual(meta["rating_value"], 4.8)
        self.assertEqual(meta["review_count"], 124)
        self.assertTrue(all(fields.values()))

    def test_european_and_multivariant_price_matching(self):
        self.assertAlmostEqual(audit.parse_price_float("199,00"), 199.0)
        self.assertAlmostEqual(audit.parse_price_float("1.299,50"), 1299.5)
        self.assertAlmostEqual(audit.parse_price_float("$1,299.50"), 1299.5)
        self.assertFalse(audit.prices_mismatch(["199.00", "249.00"], ["199,00"]))
        self.assertTrue(audit.prices_mismatch(["199.00"], ["249.00"]))

    def test_image_heavy_and_alt_detection(self):
        thin_body = (
            "<p>Great quality product.</p>"
            + "".join("<img src='a.jpg'/>" for _ in range(5))
            + "<img src='b.jpg' alt='Waterproof nylon fabric detail'/>"
        )
        res = audit.analyze_content_structure_extended(
            "<html><body><main></main></body></html>", thin_body
        )
        self.assertEqual(res["word_count"], 3)
        self.assertEqual(res["image_count"], 6)
        self.assertEqual(res["missing_alt_count"], 5)
        self.assertFalse(res["has_table"])
        self.assertFalse(res["has_details"])
        self.assertTrue(res["image_heavy"])

    def test_theme_section_rich_specs_avoid_false_image_heavy(self):
        short_body = "<p>Compact travel backpack.</p>"
        rich_main = (
            "<html><body><main>"
            + "<p>"
            + " ".join(["Durable waterproof nylon backpack dimensions 45cm weight 900g laptop sleeve"] * 25)
            + "</p>"
            + "<details><summary>FAQ & Specs</summary><p>Carry-on approved. Weight 900g, Material: Nylon.</p></details>"
            + "<table><tr><td>Capacity</td><td>28L</td></tr></table>"
            + "</main></body></html>"
        )
        res = audit.analyze_content_structure_extended(rich_main, short_body)
        self.assertFalse(res["image_heavy"])
        self.assertTrue(res["has_table"])
        self.assertTrue(res["has_details"])
        self.assertTrue(res["has_faq"])
        self.assertTrue(res["has_spec_keywords"])

    def test_shipping_details_accordion_not_counted_as_spec_and_size_chart_image_trapped(self):
        html = """
        <html><body><main>
          <p>Lightweight hoodie for daily wear.</p>
          <img src="https://cdn.example.com/files/hoodie-size-chart.png" alt="" />
          <details><summary>Shipping & Returns</summary><p>Free shipping over $50.</p></details>
        </main></body></html>
        """
        res = audit.analyze_content_structure_extended(html, None)
        self.assertFalse(res["has_details"])
        self.assertIn("hoodie-size-chart.png", res["spec_image_traps"])
        self.assertTrue(res["image_heavy"])

    def test_policy_body_only_and_robots_meta_noai(self):
        # Header mentions '24 hours', but policy body is vague -> should be flagged WARN
        vague_policy_html = (
            "<html><body><header>Ships in 24 hours!</header>"
            "<div class='shopify-policy__body'>"
            + "We care deeply about customer satisfaction and handle requests case by case. " * 3
            + "</div></body></html>"
        )
        ok, _reason, body = audit._extract_policy_body_text(_mock_response(200, vague_policy_html))
        self.assertTrue(ok)
        self.assertIsNone(audit.POLICY_NUMBER_PATTERN.search(body))

        noai_resp = _mock_response(200, "<html><body>Hi</body></html>", extra_headers={"X-Robots-Tag": "noai"})
        self.assertTrue(audit.detect_robots_meta_block(noai_resp))


class TestWafAndPoliciesAndCatalog(unittest.TestCase):
    def test_waf_block_detection(self):
        cf_403 = _mock_response(
            403,
            "<html><title>Just a moment...</title><body>cf-browser-verification</body></html>",
            extra_headers={"Server": "cloudflare", "cf-mitigated": "challenge"},
        )
        blocked, reason = audit.detect_waf_block(cf_403)
        self.assertTrue(blocked)
        self.assertIn("Cloudflare", reason)

    def test_policy_soft_404_and_password_redirect_rejected(self):
        soft_404 = _mock_response(
            200,
            "<html><head><title>404 Not Found - Demo Store</title></head><body><main>"
            + "x" * 300
            + "</main></body></html>",
            url="https://demo-store.example/policies/refund-policy",
        )
        pwd_resp = _mock_response(
            200,
            "<html><head><title>Opening Soon</title></head><body><main>"
            + "x" * 300
            + "</main></body></html>",
            url="https://demo-store.example/password",
        )
        valid_policy = _mock_response(
            200,
            "<html><body><div class='shopify-policy__body'>"
            + "Standard 30-day return policy applies to all unused items."
            + "</div></body></html>",
            url="https://demo-store.example/policies/shipping-policy",
        )
        self.assertEqual(audit._is_valid_policy_response(soft_404), (False, "soft-404"))
        self.assertEqual(audit._is_valid_policy_response(pwd_resp), (False, "password-protected"))
        self.assertEqual(audit._is_valid_policy_response(valid_policy), (True, "200"))

    def test_discover_products_limit_zero_and_non_dict_payload(self):
        sess = MagicMock()
        check_skip, prods = audit.discover_products(
            sess, "https://demo-store.example", limit=0, explicit_urls=[], timeout=5
        )
        self.assertEqual(check_skip.status, "SKIP")
        self.assertEqual(prods, [])
        sess.get.assert_not_called()

        sess.get.return_value = _mock_response(200, "[]", "application/json")
        check_arr, prods_arr = audit.discover_products(
            sess, "https://demo-store.example", limit=2, explicit_urls=[], timeout=5
        )
        self.assertEqual(check_arr.status, "WARN")
        self.assertEqual(prods_arr, [])


class TestEndToEndMockedAudit(unittest.TestCase):
    def _build_routes(self):
        return {
            "https://demo-store.example": _mock_response(
                200,
                "<html><head><script>Shopify.currency = {\"active\":\"USD\"};</script></head><body><main>Demo</main></body></html>",
                "text/html",
            ),
            "https://demo-store.example/robots.txt": _mock_response(
                200, "User-agent: *\nAllow: /\n", "text/plain"
            ),
            "https://demo-store.example/sitemap.xml": _mock_response(
                200,
                "<?xml version='1.0'?><sitemapindex><sitemap><loc>https://demo-store.example/sitemap_products_1.xml</loc></sitemap></sitemapindex>",
                "application/xml",
            ),
            "https://demo-store.example/agents.md": _mock_response(
                200, "<!DOCTYPE html><html><body>Storefront 404</body></html>", "text/html"
            ),
            "https://demo-store.example/llms.txt": _mock_response(404, "Not Found", "text/plain"),
            "https://demo-store.example/products.json?limit=2": _mock_response(
                200,
                json.dumps(
                    {
                        "products": [
                            {
                                "title": "Portable Espresso Maker",
                                "handle": "portable-espresso",
                                "body_html": "<p>Compact coffee maker.</p><img src='1.jpg'/><img src='2.jpg'/><img src='3.jpg'/><img src='4.jpg'/><img src='5.jpg'/>",
                                "variants": [
                                    {"title": "Default Title", "price": "129.00", "sku": "PEM-01", "barcode": ""}
                                ],
                            }
                        ]
                    }
                ),
                "application/json",
            ),
            "https://demo-store.example/products/portable-espresso": _mock_response(
                200,
                """
                <html><head>
                <link rel="canonical" href="https://demo-store.example/products/portable-espresso" />
                <script type="application/ld+json">
                {"@type": "Product", "name": "Portable Espresso Maker", "sku": "PEM-01",
                 "offers": {"@type": "Offer", "price": "149.00", "priceCurrency": "USD", "availability": "InStock"}}
                </script></head><body><main><p>Compact coffee maker.</p></main></body></html>
                """,
                "text/html",
            ),
            "https://demo-store.example/policies/shipping-policy": _mock_response(
                200,
                "<html><body><div class='shopify-policy__body'>"
                + "Shipping takes 3-5 business days in the US." * 3
                + "</div></body></html>",
                "text/html",
                url="https://demo-store.example/policies/shipping-policy",
            ),
            "https://demo-store.example/policies/refund-policy": _mock_response(
                404, "Not Found", "text/html", url="https://demo-store.example/policies/refund-policy"
            ),
            "https://demo-store.example/policies/privacy-policy": _mock_response(
                200,
                "<html><body><div class='shopify-policy__body'>"
                + "We respect your privacy and never sell data." * 3
                + "</div></body></html>",
                "text/html",
                url="https://demo-store.example/policies/privacy-policy",
            ),
            "https://demo-store.example/policies/terms-of-service": _mock_response(
                200,
                "<html><body><div class='shopify-policy__body'>"
                + "By using this site you agree to these terms." * 3
                + "</div></body></html>",
                "text/html",
                url="https://demo-store.example/policies/terms-of-service",
            ),
        }

    def test_soft_404_price_mismatch_and_bilingual_reports(self):
        routes = self._build_routes()
        sess = MagicMock()
        sess.headers = {}
        sess.get.side_effect = lambda url, **kwargs: routes[url]

        report_en, checks, audits = audit.run_audit(
            "demo-store.example", product_limit=2, session=sess, lang="en"
        )
        self.assertIn("soft-404", report_en)
        self.assertIn("PRICE MISMATCH", report_en)
        self.assertIn("IMAGE-HEAVY", report_en)
        self.assertIn("shippingDetails", report_en)
        self.assertEqual(len(audits), 1)
        self.assertTrue(audits[0].price_mismatch)
        self.assertTrue(audits[0].image_heavy_flag)
        self.assertFalse(audits[0].has_static_reviews)

        sc = audit.compute_scorecard(checks, audits)
        self.assertGreaterEqual(sc.total_score, 0)
        self.assertLessEqual(sc.total_score, 100)
        self.assertEqual(len(sc.dimensions), 5)

        report_zh = audit.build_markdown_report(
            "https://demo-store.example", checks, audits, lang="zh", scorecard=sc
        )
        self.assertIn("五维体检评分总览", report_zh)
        self.assertIn("AI 导购视角模拟", report_zh)
        self.assertIn("Meta Muse 购物 Agent 专项适配评估", report_zh)
        self.assertIn("中文版 AI 落地提示词", report_zh)
        self.assertIn("English AI Agent Handoff Prompt", report_zh)
        self.assertIn("Track A", report_zh)
        self.assertIn("Track B", report_zh)
        self.assertIn("Track C", report_zh)

        report_html = audit.build_html_report(
            "https://demo-store.example", checks, audits, lang="zh", scorecard=sc
        )
        self.assertIn("<!DOCTYPE html>", report_html)
        self.assertIn("demo-store.example", report_html)
        self.assertIn("PRICE MISMATCH", report_html)
        self.assertIn("agent-handoff-zh", report_html)
        self.assertIn("agent-handoff-en", report_html)
        self.assertIn("fallbackCopy", report_html)

    def test_multicurrency_does_not_false_flag_price_mismatch(self):
        routes = self._build_routes()
        # Product JSON-LD is in EUR (119.00) while store catalog hint is USD (129.00)
        routes["https://demo-store.example/products/portable-espresso"] = _mock_response(
            200,
            """
            <html><head><script type="application/ld+json">
            {"@type": "Product", "name": "Portable Espresso Maker", "sku": "PEM-01",
             "offers": {"@type": "Offer", "price": "119.00", "priceCurrency": "EUR", "availability": "InStock"}}
            </script></head><body><main><p>Compact coffee maker.</p></main></body></html>
            """,
            "text/html",
        )
        sess = MagicMock()
        sess.headers = {}
        sess.get.side_effect = lambda url, **kwargs: routes[url]

        _report, _checks, audits = audit.run_audit(
            "demo-store.example", product_limit=2, session=sess, lang="zh"
        )
        self.assertFalse(audits[0].price_mismatch)
        self.assertTrue(audits[0].currency_mismatch_suspected)


if __name__ == "__main__":
    unittest.main()

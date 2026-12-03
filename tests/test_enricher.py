import socket

import httpcore
import httpx
import pytest

from scripts.gate0_benchmark import DEFAULT_STORES, evaluate, load_cohort, report_rows
from src.enricher import (
    StorePage,
    catalog_summary,
    detect_platform,
    enrich_stores,
    extract_emails,
    is_chargeable,
    normalize_store_url,
    tracking_signals,
)
from src.fetch import FetchResult, PublicNetworkBackend, UnsafeDestination, fetch, is_waf_blocked, make_client, public_ip
from src.main import parse_actor_input


def test_published_emails_use_visible_content_and_mailto():
    page = StorePage("""
        <img src="banner@2x.png">
        <p>error@sentry.io</p>
        <p>info@external-business.org</p>
        <a href="mailto:hello%40merchant.co?subject=hello">Email us</a>
        <script>const account = 'support@unrelated.com';</script>
        <p>person@unrelated.com</p>
    """)
    assert extract_emails(page, "merchant.co") == {"hello@merchant.co", "info@external-business.org"}


@pytest.mark.parametrize(
    ("headers", "markup", "expected"),
    [
        ({"x-shopid": "123"}, "<body>Shop</body>", "shopify"),
        ({}, '<link href="/wp-content/plugins/woocommerce/assets/css/wc.css">', "woocommerce"),
        ({}, '<img src="https://cdn.shopify.com/image.jpg">', "unknown"),
    ],
)
def test_platform_detection(headers, markup, expected):
    assert detect_platform(headers, markup)[0] == expected


def test_catalog_pricing_and_pagination():
    shopify = FetchResult("https://merchant.co", 200, {}, '{"products":[{"variants":[{"price":"50"}]}]}')
    assert catalog_summary(shopify, "shopify", "USD")["avg_price"] == 50.0
    woo = FetchResult(
        "https://merchant.co", 200, {"x-wp-total": "26"},
        '[{"prices":{"price":"2500","currency_minor_unit":0,"currency_code":"JPY"}},'
        '{"prices":{"price":"Inf","currency_minor_unit":0,"currency_code":"JPY"}}]',
    )
    catalog = catalog_summary(woo, "woocommerce")
    assert (catalog["avg_price"], catalog["catalog_total"], catalog["has_more_than_25_products"]) == (2500, 26, True)


def test_static_consent_ignores_library_keywords():
    empty = tracking_signals('const names = "ad_storage ad_user_data ad_personalization analytics_storage";')
    assert not empty["consent_v2"]
    explicit = tracking_signals("""gtag('consent', 'default', {ad_user_data: 'denied', ad_storage: 'denied'});""")
    assert explicit["consent_v2"] == {"ad_user_data", "ad_storage"}


def test_waf_detection():
    assert is_waf_blocked(403, {}, "")
    assert is_waf_blocked(429, {}, "")
    assert is_waf_blocked(200, {"cf-mitigated": "challenge"}, "")
    assert is_waf_blocked(503, {}, "<title>Just a moment...</title>")
    assert not is_waf_blocked(200, {}, "A normal storefront")


@pytest.mark.parametrize("url", ["http://localhost", "http://127.0.0.1", "https://user:pass@merchant.co", "http://merchant.co:8080", "file:///etc/passwd"])
def test_disallows_non_storefront_input(url):
    with pytest.raises(ValueError):
        normalize_store_url(url)


def test_public_addresses_only():
    for address in ("127.0.0.1", "::1", "::ffff:10.0.0.1", "169.254.1.1", "100.64.1.1", "224.1.2.3"):
        assert not public_ip(address)
    assert public_ip("1.1.1.1")


@pytest.mark.asyncio
async def test_transport_uses_checked_numeric_destinations(monkeypatch):
    import asyncio

    async def dns(*args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443)) for address in answers]

    async def socket_connect(self, host, *args, **kwargs):
        connected.append(host)
        return socket_marker

    answers = ["1.1.1.1"]
    connected = []
    socket_marker = object()
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", dns)
    monkeypatch.setattr(httpcore.AnyIOBackend, "connect_tcp", socket_connect)
    assert await PublicNetworkBackend().connect_tcp("merchant.co", 443) is socket_marker
    assert connected == ["1.1.1.1"]
    answers.append("10.0.0.2")
    with pytest.raises(UnsafeDestination):
        await PublicNetworkBackend().connect_tcp("merchant.co", 443)
    assert connected == ["1.1.1.1"]
    async with make_client(2) as client:
        assert isinstance(client._transport._pool._network_backend, PublicNetworkBackend)
        assert not client.trust_env


@pytest.mark.asyncio
async def test_redirect_to_non_storefront_is_never_requested():
    seen = []

    def handle(request):
        seen.append(request.url.host)
        return httpx.Response(302, headers={"Location": "https://localhost/private"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await fetch(client, "https://merchant.co")
    assert not result.ok
    assert seen == ["merchant.co"]


@pytest.mark.asyncio
async def test_enricher_canonical_redirect_and_configured_signals():
    visited = []

    def handle(request):
        visited.append(str(request.url))
        if request.url.host == "merchant.co":
            return httpx.Response(301, headers={"Location": "https://www.merchant.co/"})
        if request.url.host == "www.googletagmanager.com":
            return httpx.Response(200, headers={"content-type": "application/javascript"}, text='var id = "AW-123456789";')
        if request.url.path == "/":
            return httpx.Response(200, html="""
                <script>Shopify.shop = "merchant.myshopify.com";</script>
                <script>const id = "GTM-123456";</script>
                <a href="/pages/contact">Contact</a>
                <a href="https://merchant.co.evil.example/contact">Elsewhere</a>
            """)
        if request.url.path == "/pages/contact":
            return httpx.Response(200, html='<a href="mailto:hello@merchant.co">Email</a>')
        if request.url.path == "/products.json":
            return httpx.Response(200, json={"products": [{"variants": [{"price": "60.00"}]}]})
        if request.url.path == "/meta.json":
            return httpx.Response(200, json={"currency": "USD"})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        rows = await enrich_stores(["merchant.co"], client=client)
        off_rows = await enrich_stores(["merchant.co"], extract_contacts=False, deep_gtm_xray=False, client=client)
    item = rows[0]
    assert item["status"] == "ok" and item["platform"] == "shopify" and is_chargeable(item)
    assert item["contacts"]["email_sources"] == {"hello@merchant.co": "https://www.merchant.co/pages/contact"}
    assert item["catalog"]["avg_price"] == 60.0
    assert item["tech_stack"]["xray_hidden_signals"]["google_ads"] == ["AW-123456789"]
    assert "google_ads_review_consent_configuration" in item["qualification"]["ad_leak_flags"]
    assert not any("merchant.co.evil.example" in url for url in visited)
    assert not off_rows[0]["contacts"]["emails"] and not off_rows[0]["tech_stack"]["gtm_containers_fetched"]


@pytest.mark.asyncio
async def test_http_errors_are_not_successful_or_chargeable():
    redirect = httpx.MockTransport(lambda _: httpx.Response(404, text="Not found"))
    async with httpx.AsyncClient(transport=redirect) as client:
        rows = await enrich_stores(["merchant.co"], client=client)
    assert rows[0]["status"] == "http_error" and not is_chargeable(rows[0])


def test_actor_input_validation():
    assert parse_actor_input({"storeUrls": ["merchant.co"]}) == (["merchant.co"], 6, True, True)
    with pytest.raises(ValueError):
        parse_actor_input({"storeUrls": ["merchant.co"], "maxConcurrency": 0})
    with pytest.raises(ValueError):
        parse_actor_input({"storeUrls": ["merchant.co"], "extractContacts": "false"})


def test_gate_compares_platform_labels_and_uses_nearest_rank_p95():
    results = [
        {
            "status": "ok", "http_status": 200, "platform": "shopify",
            "latency_s": 25 if index == 19 else 2,
            "contacts": {"emails": ["hello@redacted.co"]}, "qualification": {"ad_leak_flags": ["signal"]},
        }
        for index in range(20)
    ]
    rows = report_rows(DEFAULT_STORES, results)
    assert "hello@redacted.co" not in repr(rows)
    report = evaluate(rows, 80)
    assert report["p95_latency_s"] == 2
    assert report["platform_accuracy_pct"] == 60.0
    assert report["verdict"] == "KILL"
    for index, row in enumerate(rows):
        row["platform"] = row["expected"]
        if index < 4:
            row["status"] = "waf_blocked"
    report = evaluate(rows, 80)
    assert report["waf_rate_pct"] == 20.0 and not report["gates"]["waf"]
    assert report["verdict"] == "CONDITIONAL_TUNING"
    rows[3]["status"] = "ok"
    assert evaluate(rows, 80)["verdict"] == "GO"


def test_custom_cohort_has_twenty_distinct_labeled_stores():
    assert load_cohort(",".join(f"{domain}={platform}" for domain, platform in DEFAULT_STORES.items())) == DEFAULT_STORES
    with pytest.raises(ValueError):
        load_cohort("merchant.co=shopify,merchant.co=woocommerce")

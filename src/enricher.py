"""Analyze storefronts using public pages, catalogs and published tag scripts."""
from __future__ import annotations

import asyncio
import json
import math
import re
import time
from html.parser import HTMLParser
from typing import Any
from urllib.parse import unquote, urljoin

import httpx

from src.fetch import FetchResult, fetch, make_client, validate_url

EMAIL_RE = re.compile(r"(?<![\w.+%-])[a-z0-9][a-z0-9._%+-]{0,63}@[a-z0-9.-]+\.[a-z]{2,24}\b", re.I)
CONTACT_PATH = re.compile(r"contact|privacy|terms|polic(?:y|ies)|legal|imprint|impressum|mentions|about|support|kontakt", re.I)
ASSET_EXT = re.compile(r"\.(?:png|jpe?g|gif|svg|webp|ico|css|js|woff2?|pdf|zip)$", re.I)
ROLE_EMAIL = re.compile(
    r"^(?:info|hello|sales|support|contact|help|privacy|dpo|office|service|orders|legal|"
    r"team|press|partners|wholesale|admin|customer[._-]?(?:care|service)|bonjour|"
    r"serviceclient|kontakt|assistance|commerce|shop|store)(?:[._+-]|$)", re.I,
)
JUNK_DOMAINS = {
    "example.com", "example.net", "example.org", "domain.com", "sentry.io", "wixpress.com",
    "shopify.com", "wordpress.org", "wordpress.com", "w3.org", "schema.org", "klaviyo.com",
    "onetrust.com", "cookiebot.com", "google.com", "cloudflare.com", "facebook.com", "instagram.com",
}
SOCIAL_PATHS = {
    "instagram.com": ("instagram", re.compile(r"/[\w.-]+/?$")),
    "facebook.com": ("facebook", re.compile(r"/[\w.-]+/?$")),
    "tiktok.com": ("tiktok", re.compile(r"/@[\w.-]+/?$")),
    "linkedin.com": ("linkedin", re.compile(r"/company/[\w.-]+/?$")),
    "youtube.com": ("youtube", re.compile(r"/(?:@|channel/|c/)[\w.-]+/?$")),
}
SOCIAL_NOISE = {"sharer", "sharer.php", "share", "intent", "plugins", "shopify", "explore"}
GTM_RE = re.compile(r"\bGTM-[A-Z0-9]{4,12}\b")
GA4_RE = re.compile(r"\bG-[A-Z0-9]{8,12}\b")
AW_RE = re.compile(r"\bAW-[0-9]{7,12}\b")
CONSENT_V2 = {"ad_storage", "analytics_storage", "ad_user_data", "ad_personalization"}
CONSENT_COMMAND = re.compile(r"""['"]consent['"]\s*,\s*['"](?:default|update)['"]\s*,\s*\{([^}]{1,2000})""", re.I)
CONSENT_SETTING = re.compile(r"""['"]?(\w+)['"]?\s*:\s*['"](?:granted|denied)['"]""", re.I)
SGTM_RE = re.compile(r"""['"]?\b(?:transport_url|server_container_url)\b['"]?\s*:""", re.I)
PLATFORM_PATTERNS = {
    "shopify": re.compile(r"Shopify\.(?:shop|theme)\s*=|cdn\.shopify\.com/shopifycloud/|Shopify\.routes", re.I),
    "woocommerce": re.compile(
        r"wp-content/plugins/woocommerce|wc-ajax|woocommerce-(?:no-js|page|js)|wc-block-components", re.I,
    ),
}
AD_PIXEL_PATTERNS = {
    "Meta Pixel": r"connect\.facebook\.net/[^\s\"']+/fbevents\.js|fbq\(['\"]init['\"]",
    "TikTok Pixel": r"analytics\.tiktok\.com/i18n/pixel|ttq\.load\(",
    "LinkedIn Insight": r"snap\.licdn\.com/[^\s\"']*insight|min\.js.{0,100}_linkedin_partner_id|_linkedin_partner_id\s*=",
    "Pinterest Tag": r"s\.pinimg\.com/ct/core\.js|pintrk\(['\"]load['\"]",
    "Bing UET": r"bat\.bing\.com/bat\.js",
}
APP_STACK_PATTERNS = {
    "Klaviyo": ("retention", r"static\.klaviyo\.com|klaviyo\.com/onsite|_learnq"),
    "Omnisend": ("retention", r"omnisnippet1\.com|cdn\.omnisend\.com"),
    "Mailchimp": ("retention", r"chimpstatic\.com|list-manage\.com"),
    "Attentive": ("retention", r"cdn\.attn\.tv|attentivemobile\.com"),
    "Postscript": ("retention", r"sdk\.postscript\.io"),
    "Judge.me": ("reviews", r"judge\.me|jdgm-"),
    "Loox": ("reviews", r"loox\.io"),
    "Yotpo": ("reviews", r"yotpo\.com"),
    "Okendo": ("reviews", r"okendo\.io"),
    "Stamped": ("reviews", r"stamped\.io"),
    "Reviews.io": ("reviews", r"widget\.reviews\.io"),
    "Trustpilot": ("reviews", r"widget\.trustpilot\.com"),
    "Gorgias": ("support", r"config\.gorgias\.chat|gorgias\.io"),
    "Zendesk": ("support", r"static\.zdassets\.com|zendesk\.com"),
    "Recharge": ("subscriptions", r"rechargecdn\.com|rechargepayments"),
    "Triple Whale": ("analytics", r"api\.config-security\.com|triple_pixel"),
    "Hotjar": ("analytics", r"static\.hotjar\.com|hjid\s*:"),
    "Microsoft Clarity": ("analytics", r"clarity\.ms/tag"),
    "OneTrust": ("cmp", r"onetrust|optanon|cdn\.cookielaw\.org"),
    "Cookiebot": ("cmp", r"consent\.cookiebot\.com"),
    "Didomi": ("cmp", r"sdk\.privacy-center\.org|didomi\.io"),
    "Usercentrics": ("cmp", r"usercentrics\.eu"),
    "CookieYes": ("cmp", r"cookieyes\.com"),
    "Pandectes": ("cmp", r"pandectes\.io"),
}


class StorePage(HTMLParser):
    def __init__(self, html: str) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []
        self.text: list[str] = []
        self._hidden: str | None = None
        self.feed(html)
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._hidden:
            return
        if tag in {"script", "style", "template"}:
            self._hidden = tag
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href.strip())

    def handle_endtag(self, tag: str) -> None:
        if tag == self._hidden:
            self._hidden = None

    def handle_data(self, data: str) -> None:
        if not self._hidden and "@" in data:
            self.text.append(data)


def normalize_store_url(raw: str) -> tuple[str, str]:
    cleaned = raw.strip()
    if "://" not in cleaned:
        cleaned = f"https://{cleaned}"
    parsed = validate_url(cleaned)
    host = parsed.raw_host.decode()
    return f"{parsed.scheme}://{host}", host.removeprefix("www.")


def extract_emails(page: StorePage, domain: str) -> set[str]:
    sources = page.text + [
        unquote(link[7:].partition("?")[0]) for link in page.links if link.lower().startswith("mailto:")
    ]
    emails = set()
    for source in sources:
        for email in EMAIL_RE.findall(source):
            email = email.lower()
            local, host = email.rsplit("@", 1)
            if any(host == junk or host.endswith("." + junk) for junk in JUNK_DOMAINS):
                continue
            if ASSET_EXT.search(email) or ".." in email or local in {"test", "example", "email", "name", "user"}:
                continue
            if same_domain(host, domain) or ROLE_EMAIL.match(local):
                emails.add(email)
    return emails


def same_domain(host: str, domain: str) -> bool:
    return bool(domain) and (host == domain or host.endswith("." + domain))


def extract_contacts_from_pages(pages: list[FetchResult], domain: str) -> dict[str, Any]:
    emails: dict[str, str] = {}
    phones: set[str] = set()
    socials: dict[str, str] = {}
    for response in pages:
        page = StorePage(response.text)
        for email in extract_emails(page, domain):
            emails.setdefault(email, response.url)
        for link in page.links:
            if link.lower().startswith("tel:"):
                clean = re.sub(r"[^\d+]", "", unquote(link[4:].partition(";")[0]))
                if re.fullmatch(r"\+?\d{8,15}", clean):
                    phones.add(clean)
                continue
            try:
                url = httpx.URL(link)
            except httpx.InvalidURL:
                continue
            social = SOCIAL_PATHS.get(url.host.removeprefix("www."))
            if url.scheme in {"http", "https"} and social:
                name, pattern = social
                if pattern.fullmatch(url.path) and url.path.strip("/").lower() not in SOCIAL_NOISE:
                    socials.setdefault(name, str(url.copy_with(query=None, fragment=None)))
    ranked = sorted(emails, key=lambda email: (
        not same_domain(email.rsplit("@", 1)[1], domain), not bool(ROLE_EMAIL.match(email)), email,
    ))[:8]
    return {
        "emails": ranked,
        "primary_email": ranked[0] if ranked else None,
        "email_sources": {email: emails[email] for email in ranked},
        "phones": sorted(phones)[:5],
        "socials": socials,
        "secondary_pages_fetched": max(0, len(pages) - 1),
    }


def detect_platform(headers: dict[str, str], html: str) -> tuple[str, bool]:
    shopify = bool({"x-shopid", "x-shopify-stage"} & headers.keys() or PLATFORM_PATTERNS["shopify"].search(html))
    woo = bool(PLATFORM_PATTERNS["woocommerce"].search(html))
    if shopify and not woo:
        return "shopify", bool(re.search(r"shopify[-_]plus", html, re.I))
    if woo and not shopify:
        return "woocommerce", False
    return "unknown", False


def discover_secondary_urls(home: FetchResult, hosts: set[str], platform: str) -> list[str]:
    origin = str(httpx.URL(home.url).copy_with(path="/", query=None, fragment=None))
    candidates: dict[str, int] = {}
    for href in StorePage(home.text).links:
        try:
            url = validate_url(urljoin(home.url, href))
        except (httpx.InvalidURL, ValueError):
            continue
        if url.raw_host.decode() not in hosts or ASSET_EXT.search(url.path) or not CONTACT_PATH.search(url.path):
            continue
        clean = str(url.copy_with(query=None, fragment=None)).rstrip("/")
        candidates[clean] = 0 if re.search(r"contact|support|kontakt|impressum", url.path, re.I) else 2
    if platform == "shopify":
        defaults = ("policies/contact-information", "policies/privacy-policy", "pages/contact")
    else:
        defaults = ("contact", "privacy-policy")
    for path in defaults:
        candidates.setdefault(urljoin(origin, path), 1 if "contact" in path else 3)
    candidates.pop(home.url.rstrip("/"), None)
    return sorted(candidates, key=candidates.__getitem__)[:4]


def json_payload(text: str) -> Any:
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return None


def price_number(raw: Any, minor_unit: int = 0) -> float | None:
    try:
        value = float(raw) / (10 ** minor_unit)
    except (ValueError, TypeError, OverflowError):
        return None
    return value if math.isfinite(value) and 0 < value < 1_000_000_000 else None


def catalog_summary(response: FetchResult, platform: str, currency: str | None = None) -> dict[str, Any]:
    data = json_payload(response.text) if response.ok else None
    if platform == "shopify":
        data = data.get("products") if isinstance(data, dict) else None
    items = [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []
    prices: list[float] = []
    for item in items:
        if platform == "shopify":
            variants = item.get("variants")
            quote = variants[0] if isinstance(variants, list) and variants else None
            price = price_number(quote.get("price")) if isinstance(quote, dict) else None
        else:
            quote = item.get("prices")
            if not isinstance(quote, dict):
                continue
            currency = currency or quote.get("currency_code")
            try:
                scale = int(quote.get("currency_minor_unit", 2))
            except (TypeError, ValueError, OverflowError):
                continue
            price = price_number(quote.get("price"), scale) if 0 <= scale <= 6 else None
        if price is not None:
            prices.append(price)
    total_header = response.headers.get("x-wp-total", "")
    total = int(total_header) if platform == "woocommerce" and re.fullmatch(r"\d{1,10}", total_header) else None
    has_next = bool(re.search(r'rel="?next\b', response.headers.get("link", ""), re.I))
    catalog = {
        "currency": currency if isinstance(currency, str) and re.fullmatch("[A-Z]{3}", currency) else None,
        "sample_products": len(items),
        "price_sample_count": len(prices),
        "catalog_total": total,
        "avg_price": round(sum(prices) / len(prices), 2) if prices else None,
        "min_price": round(min(prices), 2) if prices else None,
        "max_price": round(max(prices), 2) if prices else None,
    }
    if platform == "shopify":
        catalog["has_more_than_50_products"] = True if has_next else (False if isinstance(data, list) and len(items) < 50 else None)
    elif platform == "woocommerce":
        catalog["has_more_than_25_products"] = total > 25 if total is not None else (
            True if has_next else (False if isinstance(data, list) and len(items) < 25 else None)
        )
    return catalog


def tracking_signals(text: str) -> dict[str, set[str]]:
    explicit_consent = {
        key.lower()
        for config in CONSENT_COMMAND.findall(text)
        for key in CONSENT_SETTING.findall(config)
    }
    return {
        "ga4": {match for match in GA4_RE.findall(text) if not match.startswith("G-XXXX")},
        "google_ads": set(AW_RE.findall(text)),
        "ad_pixels": {name for name, pattern in AD_PIXEL_PATTERNS.items() if re.search(pattern, text, re.I)},
        "consent_v2": explicit_consent & CONSENT_V2,
    }


def qualify(tags: dict[str, Any], catalog: dict[str, Any]) -> dict[str, Any]:
    ads_observed = bool(tags["ad_pixels"] or tags["google_ads_ids"])
    categories = tags["apps_by_category"]
    flags: list[str] = []
    score = 0
    if ads_observed and not categories.get("retention"):
        flags.append("ad_tags_no_known_retention_app_observed")
        score += 30
    if ads_observed and not categories.get("reviews"):
        flags.append("ad_tags_no_known_reviews_app_observed")
        score += 20
    if tags["google_ads_ids"] and not CONSENT_V2.issubset(tags["consent_v2_signals"]):
        flags.append("google_ads_review_consent_configuration")
        score += 25
    if len(tags["gtm_ids"]) > 1 or len(tags["ga4_ids"]) > 1:
        flags.append("multiple_gtm_or_ga4_ids")
        score += 15
    if catalog["sample_products"] >= 20 or (
        catalog["currency"] == "USD" and (catalog["avg_price"] or 0) >= 50
    ):
        score += 10
    hooks = {
        "ad_tags_no_known_retention_app_observed": "Ad tags observed. Ask which tools handle email retention.",
        "ad_tags_no_known_reviews_app_observed": "Ad tags observed. Ask how the storefront collects and displays reviews.",
        "google_ads_review_consent_configuration": "Google Ads identifier observed. Review consent behavior with Tag Assistant.",
        "multiple_gtm_or_ga4_ids": "Multiple IDs observed. Verify which tags fire and where conversions are counted.",
    }
    return {
        "pitch_score": score,
        "ad_leak_flags": flags,
        "outreach_hook": hooks[flags[0]] if flags else "Storefront sampled for contact, catalog and tracking signals.",
    }


async def enrich_store(
    raw_url: str,
    client: httpx.AsyncClient,
    extract_contacts: bool = True,
    deep_gtm_xray: bool = True,
) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        base_url, domain = normalize_store_url(raw_url)
    except (httpx.InvalidURL, ValueError) as exc:
        return {"domain": "", "url": "", "status": "invalid_url", "http_status": None,
                "error": str(exc), "latency_s": time.perf_counter() - started}

    home = await fetch(client, base_url, timeout=8)
    if home.status_code is None and home.error in {"ConnectError", "ConnectTimeout"} and not httpx.URL(base_url).host.startswith("www."):
        home = await fetch(client, f"{httpx.URL(base_url).scheme}://www.{domain}", timeout=4)

    result = {"domain": domain, "url": home.url, "http_status": home.status_code}
    if home.blocked:
        result.update(status="waf_blocked", error=f"HTTP {home.status_code} or access challenge")
    elif not home.ok:
        result.update(status="network_error" if home.status_code is None else "http_error",
                      error=home.error or f"No usable storefront body (HTTP {home.status_code})")
    else:
        result.update(await analyze_home(home, client, extract_contacts, deep_gtm_xray))
    result["latency_s"] = time.perf_counter() - started
    return result


async def analyze_home(
    home: FetchResult, client: httpx.AsyncClient, collect_contacts: bool, deep_gtm_xray: bool,
) -> dict[str, Any]:
    canonical = httpx.URL(home.url)
    host = canonical.raw_host.decode()
    domain = host.removeprefix("www.")
    hosts = {host, domain, f"www.{domain}"}
    origin = str(canonical.copy_with(path="/", query=None, fragment=None))
    platform, plus = detect_platform(home.headers, home.text)
    gtm_ids = sorted({tag for tag in GTM_RE.findall(home.text) if not tag.startswith("GTM-XXXX")})
    secondary = discover_secondary_urls(home, hosts, platform) if collect_contacts else []

    requests = {f"page{index}": (url, hosts) for index, url in enumerate(secondary)}
    if platform in {"shopify", "unknown"}:
        requests["shopify"] = (urljoin(origin, "products.json?limit=50"), hosts)
        if platform == "shopify":
            requests["shopify_meta"] = (urljoin(origin, "meta.json"), hosts)
    if platform in {"woocommerce", "unknown"}:
        requests["woocommerce"] = (urljoin(origin, "wp-json/wc/store/v1/products?per_page=25"), hosts)
    if deep_gtm_xray:
        for tag in gtm_ids[:2]:
            requests[tag] = (f"https://www.googletagmanager.com/gtm.js?id={tag}", {"www.googletagmanager.com"})

    outcomes = await asyncio.gather(*(fetch(client, url, allowed_hosts=allowed) for url, allowed in requests.values()))
    fetched = dict(zip(requests, outcomes, strict=True))
    pages = [home] + [page for key, page in fetched.items() if key.startswith("page") and page.ok]
    contacts = extract_contacts_from_pages(pages if collect_contacts else [], domain)
    candidates: dict[str, dict[str, Any]] = {}
    meta = fetched.get("shopify_meta")
    meta_info = json_payload(meta.text) if meta and meta.ok else None
    currency = meta_info.get("currency") if isinstance(meta_info, dict) else None
    if not currency:
        match = re.search(r"""Shopify\.currency\s*=\s*\{\s*["']active["']\s*:\s*["']([A-Z]{3})""", home.text)
        currency = match.group(1) if match else None
    for candidate in ("shopify", "woocommerce"):
        response = fetched.get(candidate)
        if response:
            candidates[candidate] = catalog_summary(response, candidate, currency if candidate == "shopify" else None)
    if platform == "unknown":
        observed = [name for name, catalog in candidates.items() if catalog["sample_products"] and catalog["price_sample_count"]]
        if len(observed) == 1:
            platform = observed[0]
    catalog = candidates.get(platform) or catalog_summary(FetchResult(origin), platform)

    gtm_scripts = [script.text for key, script in fetched.items() if key.startswith("GTM-") and script.ok]
    html_signals = tracking_signals(home.text)
    script_signals = tracking_signals("\n".join(gtm_scripts))
    hidden = {kind: sorted(found - html_signals[kind]) for kind, found in script_signals.items()}
    combined = {kind: sorted(found | html_signals[kind]) for kind, found in script_signals.items()}
    tech_corpus = "\n".join([home.text, *gtm_scripts])
    apps: dict[str, list[str]] = {}
    for name, (category, pattern) in APP_STACK_PATTERNS.items():
        if re.search(pattern, tech_corpus, re.I):
            apps.setdefault(category, []).append(name)
    tags = {
        "apps": sorted(name for group in apps.values() for name in group),
        "apps_by_category": apps,
        "gtm_ids": gtm_ids,
        "gtm_containers_fetched": len(gtm_scripts),
        "ga4_ids": combined["ga4"],
        "google_ads_ids": combined["google_ads"],
        "ad_pixels": combined["ad_pixels"],
        "consent_v2_signals": combined["consent_v2"],
        "sgtm_detected": bool(SGTM_RE.search(tech_corpus)),
        "xray_hidden_signals": hidden,
        "xray_added_value": any(hidden.values()),
    }
    return {
        "status": "ok", "platform": platform, "shopify_plus_hint": plus,
        "contacts": contacts, "catalog": catalog, "tech_stack": tags, "qualification": qualify(tags, catalog),
    }


def is_chargeable(item: dict[str, Any]) -> bool:
    return item["status"] == "ok" and item["platform"] in PLATFORM_PATTERNS and bool(
        item["contacts"]["primary_email"] or item["catalog"]["sample_products"] or item["tech_stack"]["ga4_ids"]
        or item["tech_stack"]["google_ads_ids"] or item["tech_stack"]["ad_pixels"]
    )


async def enrich_stores(
    raw_urls: list[str],
    max_concurrency: int = 6,
    extract_contacts: bool = True,
    deep_gtm_xray: bool = True,
    *,
    client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    if type(max_concurrency) is not int or not 1 <= max_concurrency <= 15:
        raise ValueError("maxConcurrency must be an integer between 1 and 15")
    if client is None:
        async with make_client(max_concurrency) as owned_client:
            return await enrich_stores(raw_urls, max_concurrency, extract_contacts, deep_gtm_xray, client=owned_client)

    limit = asyncio.Semaphore(max_concurrency)

    async def process(url: str) -> dict[str, Any]:
        async with limit:
            return await enrich_store(url, client, extract_contacts, deep_gtm_xray)

    return await asyncio.gather(*(process(url) for url in raw_urls))

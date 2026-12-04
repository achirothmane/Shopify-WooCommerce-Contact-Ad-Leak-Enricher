# Shopify Email Scraper & WooCommerce Store Leads

Find published storefront contact emails and their source pages, then qualify Shopify and WooCommerce leads with sampled catalog prices, Klaviyo and other app signatures, Google Tag Manager and advertising tags. Use the results as an Ad-Leak auditor for agency review and send structured rows to Clay, n8n or an MCP client.

[Run the Actor on Apify](https://apify.com/argos.caos/shopify-woocommerce-contact-ad-leak-enricher)

## Real output example

Selected fields from the live Apify run for `allbirds.com`. The published email address is redacted. Flags identify things to review before reaching out to a store.

```json
{
  "domain": "allbirds.com",
  "platform": "shopify",
  "primary_email": "[redacted]",
  "avg_price": 50.44,
  "currency": "USD",
  "pitch_score": 50,
  "ad_leak_flags": [
    "google_ads_review_consent_configuration",
    "multiple_gtm_or_ga4_ids"
  ],
  "outreach_hook": "Google Ads identifier observed. Review consent behavior with Tag Assistant."
}
```

## Pricing

| Activity | Price |
| --- | ---: |
| One qualified Shopify or WooCommerce storefront | $0.005 |
| 1,000 qualified storefronts | $5.00 |
| Blocked or failed storefront | $0 |
| Startup and separate platform usage fees | $0 |

A result qualifies when the Actor detects Shopify or WooCommerce and finds a published email, catalog sample or tracking signal. The `billed` field marks rows for which Apify confirmed the `store-enriched` event. Set a maximum cost per run to cap the charge.

## Quick setup for Clay, n8n and MCP

| Tool | Setup |
| --- | --- |
| Clay | Add **Run Apify Actor**, choose this Actor, and map your store-domain column into `storeUrls`. Use the [starter CSV and field mapping](https://github.com/achirothmane/Shopify-WooCommerce-Contact-Ad-Leak-Enricher/tree/main/integrations). |
| n8n | Import the [ready-to-run workflow](https://raw.githubusercontent.com/achirothmane/Shopify-WooCommerce-Contact-Ad-Leak-Enricher/main/integrations/n8n-storefront-enricher.json), add your Apify token as a Header Auth credential, and run the sample domains or connect Google Sheets using the [integration guide](https://github.com/achirothmane/Shopify-WooCommerce-Contact-Ad-Leak-Enricher/blob/main/integrations/README.md#n8n). |
| MCP | Connect your client to [Apify MCP](https://docs.apify.com/mcp), authorize your Apify account, and select the Actor from its Store page using the setup prompt. Pass the same `storeUrls` input and review the run cost before starting. |

## Run a batch

```json
{
  "storeUrls": ["allbirds.com", "houseofmalt.co.uk"],
  "maxConcurrency": 5,
  "extractContacts": true,
  "deepGtmXray": true
}
```

The dataset includes a **Storefront leads** view for contacts, prices, scores and flags, and a **Collection and billing** view for status and charge confirmation. API users can use the top-level columns or the detailed `contacts`, `catalog`, `tech_stack` and `qualification` objects. Prices reflect the sampled products and their reported currency. Verify email deliverability and tag behavior independently when your workflow requires them. Storefront signatures indicate technology observed during the run. An ad tag or review flag alone does not establish ad spend, a tracking failure or a consent violation.

## Verification for maintainers

The [Gate-0 workflow](https://github.com/achirothmane/Shopify-WooCommerce-Contact-Ad-Leak-Enricher/actions) tests the same extraction engine on 20 labeled storefronts and records WAF responses, coverage, accuracy, peak RSS and p95 latency. The [production source](https://github.com/achirothmane/Shopify-WooCommerce-Contact-Ad-Leak-Enricher) builds from `main`. Local verification uses these commands.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m scripts.gate0_benchmark
```

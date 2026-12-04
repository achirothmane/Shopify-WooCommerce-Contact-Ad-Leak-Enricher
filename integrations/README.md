# Use the storefront enricher in n8n and Clay

Select the [published Actor](https://apify.com/argos.caos/shopify-woocommerce-contact-ad-leak-enricher) as `argos.caos/shopify-woocommerce-contact-ad-leak-enricher`. Keep your Apify token in the integration credential.

## n8n

1. Import [n8n-storefront-enricher.json](./n8n-storefront-enricher.json) into n8n.
2. In **Enrich Stores via Apify**, choose Generic **Header Auth**. Create a credential with header name `Authorization` and value `Bearer <Apify token>`.
3. For a first test, leave `spreadsheetId` empty in **Workflow Settings** and run the workflow manually. The two sample storefronts appear in **Normalize and Qualify Results**. This calls the paid Actor, even in sample mode.
4. For Google Sheets mode, create the tabs below, put your spreadsheet ID in **Workflow Settings**, and connect your Google Sheets credential in **Read Store Domains** and **Upsert Store Results**. Use one execution at a time per spreadsheet.

| Sheet tab | Setup |
| --- | --- |
| `Domains` | Put `domain` in A1. Enter storefront domains or HTTP(S) URLs below it, one per row. |
| `Results` | Paste the tab-separated column headers below into A1. This tab holds the current row for each normalized domain. |
| `Qualified Leads` | Paste `=IFNA(QUERY(Results!A:M,"select * where M = 'Qualified Leads'",1),Results!A1:M1)` into A1. |
| `Needs Review` | Paste `=IFNA(QUERY(Results!A:M,"select * where M = 'Needs Review'",1),Results!A1:M1)` into A1. |

```text
domain	platform	primary_email	email_sources	avg_price	currency	pitch_score	ad_leak_flags	outreach_hook	status	billed	enriched_at	review_state
```

Sheets updates `Results` by `domain`. Both review tabs recalculate when a store changes status. The default review rule requires `status = ok`, a published email, and `pitch_score >= 40`. `email_sources` contains the email-to-source mapping as JSON. The `billed` field records whether Apify confirmed a charge, independently of your review threshold.

The Actor costs $0.005 per billable store and $0 for blocked or failed stores. Available Apify account credits can cover eligible charges. Each request uses 256 MB, a 60-second Actor timeout, and at most 20 domains. Before sending any request, the workflow checks that the sum of per-batch caps fits `maxWorkflowChargeUsd` (default $0.10). Raise the budget or shorten the input if the guard stops execution.

If a request fails or results are incomplete, inspect the Apify run history before retrying. A storefront can be charged even if an HTTP response or the later Sheets write fails. Use a fresh `Results` tab or remove pre-existing duplicate keys before repurposing an existing sheet.

[n8n workflow import](https://docs.n8n.io/workflows/export-import/) · [Apify synchronous dataset API](https://docs.apify.com/api/v2/actor-run-sync-get-dataset-items-post)

## Clay

1. Import [clay-storefronts.csv](./clay-storefronts.csv) or use an existing domain column.
2. Add **Run Apify Actor**, connect your Apify account in Clay and select the Actor linked above.
3. Use this input and replace `STORE_DOMAIN_TOKEN` with the **Store Domain** column token in Clay's editor. For a manual test, use `"allbirds.com"` in its place.
4. Turn off **Auto-update** while testing, run a sample row and map the first returned dataset item.

```text
{"storeUrls":[STORE_DOMAIN_TOKEN],"maxConcurrency":1,"extractContacts":true,"deepGtmXray":true}
```

| Clay column | JSON field on each result |
| --- | --- |
| Store | `domain` |
| Status | `status` |
| Platform | `platform` |
| Published email | `primary_email` |
| Email source pages | `contacts.email_sources` |
| Number of sampled products | `catalog.sample_products` |
| Average sample price | `avg_price` |
| Currency | `currency` |
| Pitch score | `pitch_score` |
| Review signals | `ad_leak_flags` |
| Review prompt | `outreach_hook` |
| Event confirmed | `billed` |

An inaccessible storefront returns its collection status with `billed: false`. The Ad-Leak flags identify possible follow-up checks based on observable signals.

[Clay Apify integration](https://university.clay.com/docs/apify-integration-overview)

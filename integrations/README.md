# Use the storefront enricher in n8n and Clay

Select the [published Actor](https://apify.com/argos.caos/shopify-woocommerce-contact-ad-leak-enricher) as `argos.caos/shopify-woocommerce-contact-ad-leak-enricher`. Keep your Apify token in the integration credential.

## n8n

1. Import [n8n-storefront-enricher.json](./n8n-storefront-enricher.json) into the n8n editor.
2. Open **Configure batch** and set the store URLs and spending cap. The example sends two stores and sets a USD 0.10 run cap. The workflow points to the published Actor.
3. Under **Run Actor and return stores**, create a Generic **Header Auth** credential. Set the header name to `Authorization` and its value to `Bearer <Apify token>`.
4. Run the workflow manually. The HTTP Request node returns the Actor's dataset. Use at most 20 storefronts per synchronous run.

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

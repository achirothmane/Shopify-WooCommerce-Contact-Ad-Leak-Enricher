# Use the Actor in n8n and Clay

Both integrations require a built Actor and an Apify token. Use an Apify token permitted to run the Actor and read the run dataset. Keep the token in the integration credential.

## n8n

1. Import [n8n-storefront-enricher.json](./n8n-storefront-enricher.json) into the n8n editor.
2. Open **Configure batch** and replace the Actor ID with the one shown in Apify Console. Set the store URLs and spending cap. The example sends two stores and sets a USD 0.10 run cap.
3. In **Run Actor and return stores**, create a Generic **Header Auth** credential with header name `Authorization` and value `Bearer <Apify token>`.
4. Run the workflow manually. The HTTP Request node returns the Actor's dataset. Use at most 20 storefronts per synchronous run.

[n8n workflow import](https://docs.n8n.io/workflows/export-import/) · [Apify synchronous dataset API](https://docs.apify.com/api/v2/actor-run-sync-get-dataset-items-post)

## Clay

1. Import [clay-storefronts.csv](./clay-storefronts.csv) or use an existing domain column.
2. Add the **Run Apify Actor** enrichment. Connect your Apify account in Clay, select this Actor, and use the input below. Replace `STORE_DOMAIN_TOKEN` with the **Store Domain** column token from the Clay editor. For one manual test, replace that token with a quoted literal such as `"gymshark.com"`.
3. Turn off **Auto-update** while testing. Run a sample row and create columns from the first returned dataset item.

```text
{"storeUrls":[STORE_DOMAIN_TOKEN],"maxConcurrency":1,"extractContacts":true,"deepGtmXray":true}
```

| Column | Field on each dataset item |
| --- | --- |
| Collection status | `status` |
| Platform | `platform` |
| Published email | `contacts.primary_email` |
| Email source pages | `contacts.email_sources` |
| Sampled products | `catalog.sample_products` |
| Sample price and currency | `catalog.avg_price`, `catalog.currency` |
| Review signals | `qualification.ad_leak_flags` |
| Qualification score | `qualification.pitch_score` |
| Review prompt | `qualification.outreach_hook` |

An inaccessible storefront returns a status and can have empty enrichment fields. Ad-Leak flags describe observable signals for review.

[Clay Apify integration](https://university.clay.com/docs/apify-integration-overview)

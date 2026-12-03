# Shopify & WooCommerce Contact & Ad-Leak Enricher

The Apify Actor takes public storefront URLs and returns published contacts with email source pages, sampled product prices, and observed app and tracking signatures. Ad-Leak flags are questions for agency review. Storefront and GTM scripts alone cannot establish ad spend, tag firing, Consent Mode behavior, or an attribution loss. Product prices describe the sample and do not measure average order value. Published email addresses have not been verified for ownership or deliverability.

## Gate-0 from GitHub Actions

Open **Actions → Gate-0 Unit Tests & 20-Store Live Benchmark → Summary**. Open **Run workflow** on the default branch to repeat the benchmark. To replace the default cohort, enter 20 distinct bare domains as comma-separated `domain=shopify` or `domain=woocommerce` pairs, with both labels represented. The workflow exports a per-store JSON artifact and reports contact counts in both places. Email addresses and phone numbers are available in the Actor dataset.

The default set contains the 12 proposed Shopify storefronts and eight WooCommerce storefronts, sourced from the [WooCommerce showcase](https://woocommerce.com/showcase/), [Offerman Woodshop showcase](https://cdn.featuredcustomers.com/CustomerCaseStudy.document/offerman-woodshop.pdf), and [Barefoot Buttons case study listing](https://www.casestudies.com/company/woocommerce). Platform labels are independent of the detector. Compare expected and observed labels in the report before interpreting a mismatch, because storefronts can migrate.

The benchmark uses the same engine as the Actor. It counts 403, 429, and detected challenges over all 20 attempts. Email rate, platform accuracy, and qualification coverage use reachable storefront responses. p95 uses nearest rank over all 20 completed attempts and excludes queueing before each store starts. Peak process RSS includes the Apify SDK import and is measured on the runner. A benchmark result other than `GO` fails the workflow and still writes its summary and artifact. The run does not charge for events.

## Local verification

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m scripts.gate0_benchmark
```

## Apify setup after Gate-0

Use the Actor definition in `.actor/actor.json` and the root Dockerfile. Connect the repository source to a private Actor and verify a run at 256 MiB before publishing. The proposed event `store-enriched` is USD 0.005 per result. Configure the event and price in Apify Console before enabling pay-per-event. The JSON in `.actor/pay_per_event.json` records the intended pricing. In a pay-per-event run, an accessible Shopify or WooCommerce result with a published email, catalog sample, or observed tracking signal qualifies for that event. Failed HTTP requests and unrecognized stores are free of this event.

For a manually triggered workflow and a sample Clay table, see the [n8n and Clay templates](./integrations/README.md).

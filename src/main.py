from __future__ import annotations

import asyncio

from apify import Actor

from src.enricher import enrich_stores, is_chargeable
from src.fetch import make_client

CHARGE_EVENT = "store-enriched"


def parse_actor_input(data: dict) -> tuple[list[str], int, bool, bool]:
    urls = data.get("storeUrls")
    if not isinstance(urls, list) or not 1 <= len(urls) <= 1000 or not all(
        isinstance(url, str) and 1 <= len(url.strip()) <= 2048 for url in urls
    ):
        raise ValueError("storeUrls must contain 1 to 1,000 nonempty storefront URLs")
    concurrency = data.get("maxConcurrency", 6)
    if type(concurrency) is not int or not 1 <= concurrency <= 15:
        raise ValueError("maxConcurrency must be an integer between 1 and 15")
    contacts = data.get("extractContacts", True)
    deep_gtm = data.get("deepGtmXray", True)
    if type(contacts) is not bool or type(deep_gtm) is not bool:
        raise ValueError("extractContacts and deepGtmXray must be booleans")
    return urls, concurrency, contacts, deep_gtm


def dataset_item(item: dict, *, billed: bool) -> dict:
    contacts = item.get("contacts", {})
    catalog = item.get("catalog", {})
    qualification = item.get("qualification", {})
    return {
        **item,
        "platform": item.get("platform"),
        "primary_email": contacts.get("primary_email"),
        "avg_price": catalog.get("avg_price"),
        "currency": catalog.get("currency"),
        "pitch_score": qualification.get("pitch_score"),
        "ad_leak_flags": qualification.get("ad_leak_flags", []),
        "outreach_hook": qualification.get("outreach_hook"),
        "billed": billed,
    }


async def record_result(item: dict, *, chargeable: bool, row_index: int) -> bool:
    """Write the row and report whether its charge reached the run limit."""
    budget_reached = False
    billed = False
    if chargeable:
        run_id = Actor.configuration.actor_run_id or "local"
        charge = await Actor.charge(CHARGE_EVENT, idempotency_key=f"{run_id}:{CHARGE_EVENT}:{row_index}")
        if charge.charged_count == 0 and charge.event_charge_limit_reached:
            return True
        if charge.charged_count != 1:
            raise RuntimeError("Apify did not confirm the expected store-enriched event")
        billed = True
        budget_reached = charge.event_charge_limit_reached
    record = dataset_item(item, billed=billed)
    try:
        await Actor.push_data(record)
    except Exception:
        # A charged row must remain recoverable if the dataset write fails.
        if billed:
            recovery_key = f"STORE-ENRICHED-RECOVERY-{row_index}"
            await Actor.set_value(recovery_key, record)
            Actor.log.error("Charged output retained in run storage at %s", recovery_key)
        raise
    return budget_reached


async def main() -> None:
    async with Actor:
        urls, concurrency, contacts, deep_gtm = parse_actor_input(await Actor.get_input() or {})
        manager = Actor.get_charging_manager()
        pricing = manager.get_pricing_info()
        paid_run = pricing.is_pay_per_event
        if paid_run and CHARGE_EVENT not in pricing.per_event_prices:
            raise RuntimeError(f"Configure the {CHARGE_EVENT} event in Apify Console before using pay-per-event")
        if paid_run and pricing.per_event_prices.get("apify-default-dataset-item"):
            raise RuntimeError("Disable the automatic dataset-item charge before running this Actor")
        Actor.log.info("Starting enrichment for %s stores (concurrency=%s)", len(urls), concurrency)

        try:
            async with make_client(concurrency) as client:
                start = 0
                while start < len(urls):
                    remaining = manager.calculate_max_event_charge_count_within_limit(CHARGE_EVENT) if paid_run else None
                    if remaining == 0:
                        Actor.log.info("Pay-per-event budget reached")
                        return
                    batch_size = concurrency if remaining is None else min(concurrency, remaining)
                    batch = urls[start : start + batch_size]
                    rows = await enrich_stores(batch, concurrency, contacts, deep_gtm, client=client)
                    for index, item in enumerate(rows, start=start):
                        stop = await record_result(item, chargeable=paid_run and is_chargeable(item), row_index=index)
                        if stop:
                            Actor.log.info("Pay-per-event budget reached")
                            return
                    start += len(batch)
        finally:
            if paid_run:
                Actor.log.info(
                    "%s events confirmed by Apify SDK: %s", CHARGE_EVENT, manager.get_charged_event_count(CHARGE_EVENT)
                )


if __name__ == "__main__":
    asyncio.run(main())

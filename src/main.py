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


async def main() -> None:
    async with Actor:
        urls, concurrency, contacts, deep_gtm = parse_actor_input(await Actor.get_input() or {})
        manager = Actor.get_charging_manager()
        pricing = manager.get_pricing_info()
        paid_run = pricing.is_pay_per_event
        if paid_run and CHARGE_EVENT not in pricing.per_event_prices:
            raise RuntimeError(f"Configure the {CHARGE_EVENT} event in Apify Console before using pay-per-event")
        Actor.log.info("Starting enrichment for %s stores (concurrency=%s)", len(urls), concurrency)

        async with make_client(concurrency) as client:
            for start in range(0, len(urls), concurrency):
                if paid_run and manager.calculate_max_event_charge_count_within_limit(CHARGE_EVENT) == 0:
                    Actor.log.info("Pay-per-event budget reached")
                    return
                batch = urls[start : start + concurrency]
                rows = await enrich_stores(batch, concurrency, contacts, deep_gtm, client=client)
                for item in rows:
                    if paid_run and is_chargeable(item):
                        if manager.calculate_max_event_charge_count_within_limit(CHARGE_EVENT) == 0:
                            Actor.log.info("Pay-per-event budget reached")
                            return
                        charge = await Actor.push_data(item, charged_event_name=CHARGE_EVENT)
                        if charge.charged_count != 1:
                            raise RuntimeError("Apify did not confirm the expected charge")
                        if charge.event_charge_limit_reached:
                            Actor.log.info("Pay-per-event budget reached")
                            return
                    else:
                        await Actor.push_data(item)


if __name__ == "__main__":
    asyncio.run(main())

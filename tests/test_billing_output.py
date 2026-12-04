from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src import main


@pytest.fixture
def billing_actor(monkeypatch):
    actor = SimpleNamespace(
        configuration=SimpleNamespace(actor_run_id="test-run"),
        charge=AsyncMock(),
        push_data=AsyncMock(),
        set_value=AsyncMock(),
        log=SimpleNamespace(error=lambda *args: None),
    )
    monkeypatch.setattr(main, "Actor", actor)
    return actor


@pytest.mark.asyncio
async def test_qualified_dataset_row_records_confirmed_charge(billing_actor):
    billing_actor.charge.return_value = SimpleNamespace(charged_count=1, event_charge_limit_reached=True)
    source = {
        "domain": "merchant.co",
        "status": "ok",
        "platform": "shopify",
        "contacts": {"primary_email": "info@example.net"},
        "catalog": {"avg_price": 18.5, "currency": "USD"},
        "qualification": {"pitch_score": 30, "ad_leak_flags": ["observed"], "outreach_hook": "Review tags."},
    }
    assert await main.record_result(source, chargeable=True, row_index=0)
    billing_actor.charge.assert_awaited_once_with("store-enriched", idempotency_key="test-run:store-enriched:0")
    record = billing_actor.push_data.await_args.args[0]
    assert (record["primary_email"], record["avg_price"], record["pitch_score"], record["billed"]) == (
        "info@example.net", 18.5, 30, True,
    )
    assert record["contacts"] == source["contacts"]
    assert record["qualification"] == source["qualification"]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["waf_blocked", "http_error", "invalid_url", "network_error"])
async def test_failed_rows_are_reported_without_charging(billing_actor, status):
    row = {"status": status, "domain": "merchant.co"}
    assert not main.is_chargeable(row)
    assert not await main.record_result(row, chargeable=False, row_index=1)
    billing_actor.charge.assert_not_awaited()
    output = billing_actor.push_data.await_args.args[0]
    assert output["billed"] is False
    assert output["primary_email"] is None
    assert output["ad_leak_flags"] == []


@pytest.mark.asyncio
async def test_unconfirmed_event_does_not_create_a_billed_result(billing_actor):
    billing_actor.charge.return_value = SimpleNamespace(charged_count=0, event_charge_limit_reached=True)
    assert await main.record_result({"status": "ok"}, chargeable=True, row_index=0)
    billing_actor.push_data.assert_not_awaited()


@pytest.mark.asyncio
async def test_dataset_failure_keeps_the_paid_result_recoverable(billing_actor):
    billing_actor.charge.return_value = SimpleNamespace(charged_count=1, event_charge_limit_reached=False)
    billing_actor.push_data.side_effect = RuntimeError("dataset failure")
    row = {"domain": "merchant.co", "status": "ok"}
    with pytest.raises(RuntimeError, match="dataset failure"):
        await main.record_result(row, chargeable=True, row_index=3)
    recovery_key, recovery = billing_actor.set_value.await_args.args
    assert recovery_key == "STORE-ENRICHED-RECOVERY-3"
    assert recovery["domain"] == "merchant.co" and recovery["billed"] is True

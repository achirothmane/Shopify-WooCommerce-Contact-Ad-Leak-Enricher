from __future__ import annotations

import asyncio
import json
import math
import os
import resource
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

# Include the Actor SDK import in process RSS, while keeping runs free of billing.
import apify  # noqa: F401

from src.enricher import enrich_stores, normalize_store_url

# Shopify labels are from the proposed cohort. Eight Woo storefronts have
# independent references in the Woo showcase/customer stories or case studies.
DEFAULT_STORES = {
    **dict.fromkeys(
        ("gymshark.com", "allbirds.com", "colourpop.com", "brooklinen.com", "chubbiesshorts.com",
         "mvmt.com", "ridge.com", "bombas.com", "beardbrand.com", "deathwishcoffee.com", "huel.com",
         "puravidabracelets.com"), "shopify",
    ),
    **dict.fromkeys(
        ("offermanwoodshop.com", "barefootbuttons.com", "eamesoffice.com", "coraandspink.com",
         "mandarinstone.com", "rodeo-labs.com", "jimmy-nelson.com", "cipherskincare.com"), "woocommerce",
    ),
}
GATE_LABELS = {
    "waf": ("WAF / HTTP 403 or 429", "< 20% of all"),
    "email": ("Public email found", "≥ 50% of OK"),
    "platform": ("Correct platform", "≥ 80% of OK"),
    "qualification": ("Ad-Leak review signals", "≥ 50% of OK"),
    "rss": ("Peak process RSS", "≤ 256 MiB"),
    "p95": ("Per-store latency p95", "≤ 6.0 s"),
}


def load_cohort(custom: str) -> dict[str, str]:
    if not custom.strip():
        return DEFAULT_STORES.copy()
    cohort = {}
    for item in custom.split(","):
        domain, sep, expected = item.strip().partition("=")
        if not sep or expected not in {"shopify", "woocommerce"}:
            raise ValueError("Enter 20 distinct domains as domain=shopify or domain=woocommerce")
        _, host = normalize_store_url(domain)
        if host in cohort or domain.removeprefix("www.").lower() != host:
            raise ValueError("Use distinct bare domains without paths or schemes")
        cohort[host] = expected
    if len(cohort) != 20 or len(set(cohort.values())) != 2:
        raise ValueError("Gate-0 requires 20 distinct domains and both platform labels")
    return cohort


def report_rows(cohort: dict[str, str], results: list[dict]) -> list[dict]:
    rows = []
    for (domain, expected), result in zip(cohort.items(), results, strict=True):
        contacts = result.get("contacts", {})
        tech = result.get("tech_stack", {})
        qualification = result.get("qualification", {})
        rows.append({
            "domain": domain,
            "expected": expected,
            "status": result["status"],
            "http_status": result["http_status"],
            "platform": result.get("platform"),
            "email_count": len(contacts.get("emails", [])),
            "sample_products": result.get("catalog", {}).get("sample_products"),
            "pitch_score": qualification.get("pitch_score"),
            "flags": qualification.get("ad_leak_flags", []),
            "latency_s": result["latency_s"],
            "gtm_observed": bool(tech.get("gtm_ids")),
            "xray_added_value": bool(tech.get("xray_added_value")),
            "error": result.get("error"),
        })
    return rows


def ratio(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 0.0


def evaluate(rows: list[dict], rss_mib: float) -> dict:
    ok = [row for row in rows if row["status"] == "ok"]
    statuses = Counter(row["status"] for row in rows)
    contact_count = sum(row["email_count"] > 0 for row in ok)
    correct_platform = sum(row["platform"] == row["expected"] for row in ok)
    flagged = sum(bool(row["flags"]) for row in ok)
    cohort_coverage = Counter(row["expected"] for row in ok)
    latencies = sorted(row["latency_s"] for row in rows)
    p95 = latencies[math.ceil(.95 * len(latencies)) - 1]
    waf_ratio = ratio(statuses["waf_blocked"], len(rows))
    email_ratio = ratio(contact_count, len(ok))
    platform_ratio = ratio(correct_platform, len(ok))
    flag_ratio = ratio(flagged, len(ok))
    gates = {
        "waf": waf_ratio < .20,
        "email": bool(ok) and email_ratio >= .50,
        "platform": len(cohort_coverage) == 2 and platform_ratio >= .80,
        "qualification": bool(ok) and flag_ratio >= .50,
        "rss": rss_mib <= 256,
        "p95": p95 <= 6.0,
    }
    if all(gates.values()):
        verdict = "GO"
    elif (
        gates["rss"] and waf_ratio <= .35 and email_ratio >= .35
        and platform_ratio >= .70 and len(cohort_coverage) == 2
    ):
        verdict = "CONDITIONAL_TUNING"
    else:
        verdict = "KILL"
    return {
        "verdict": verdict,
        "gates": gates,
        "status_counts": dict(statuses),
        "total_stores": len(rows),
        "ok_count": len(ok),
        "accessible_by_expected_platform": dict(cohort_coverage),
        "waf_blocked": statuses["waf_blocked"],
        "waf_rate_pct": round(waf_ratio * 100, 2),
        "stores_with_email": contact_count,
        "email_rate_pct": round(email_ratio * 100, 2),
        "correct_platform": correct_platform,
        "platform_accuracy_pct": round(platform_ratio * 100, 2),
        "flagged_stores": flagged,
        "qualification_rate_pct": round(flag_ratio * 100, 2),
        "rss_mib": round(rss_mib, 2),
        "p95_latency_s": round(p95, 3),
        "gtm_sites": sum(row["gtm_observed"] for row in ok),
        "xray_value_sites": sum(row["xray_added_value"] for row in ok),
    }


def write_summary(summary: dict, rows: list[dict]) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    total, ok = summary["total_stores"], summary["ok_count"]
    values = {
        "waf": f'{summary["waf_rate_pct"]}% ({summary["waf_blocked"]}/{total})',
        "email": f'{summary["email_rate_pct"]}% ({summary["stores_with_email"]}/{ok})',
        "platform": f'{summary["platform_accuracy_pct"]}% ({summary["correct_platform"]}/{ok})',
        "qualification": f'{summary["qualification_rate_pct"]}% ({summary["flagged_stores"]}/{ok})',
        "rss": f'{summary["rss_mib"]} MiB',
        "p95": f'{summary["p95_latency_s"]} s',
    }
    lines = [
        f'# Gate-0 verdict — `{summary["verdict"]}`', "",
        "| Metric | Result | Pass target | Gate |", "| --- | ---: | ---: | :---: |",
    ]
    for key, (label, target) in GATE_LABELS.items():
        status = "✅" if summary["gates"][key] else "❌"
        lines.append(f"| {label} | {values[key]} | {target} | {status} |")
    counts = ", ".join(f"{name} {count}" for name, count in sorted(summary["status_counts"].items()))
    lines.extend([
        "", f'Targets {total} · Status {counts} · Additional GTM signals '
        f'{summary["xray_value_sites"]}/{summary["gtm_sites"]} · Batch {summary["wall_time_s"]} s',
        "", "## Store results", "",
        "| Store | HTTP / status | Expected → observed | Emails | Sample products | Score | Signals | Seconds |",
        "| --- | --- | --- | ---: | ---: | ---: | --- | ---: |",
    ])
    for row in rows:
        flags = ", ".join(row["flags"]) or "–"
        platform = f'{row["expected"]} → {row["platform"] or "–"}'
        lines.append(
            f'| {row["domain"]} | {row["http_status"] or "–"} / {row["status"]} | {platform} | '
            f'{row["email_count"]} | {row["sample_products"] if row["sample_products"] is not None else "–"} | '
            f'{row["pitch_score"] if row["pitch_score"] is not None else "–"} | {flags} | {row["latency_s"]:.3f} |'
        )
    with open(summary_path, "a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


async def main() -> int:
    try:
        cohort = load_cohort(os.environ.get("BENCHMARK_DOMAINS", ""))
    except (ValueError, TypeError) as exc:
        print(f"Gate-0 input error: {exc}", file=sys.stderr)
        return 1
    started = time.perf_counter()
    results = await enrich_stores(list(cohort))
    elapsed = time.perf_counter() - started
    rss_mib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024**2 if sys.platform == "darwin" else 1024)
    rows = report_rows(cohort, results)
    summary = evaluate(rows, rss_mib)
    summary.update(wall_time_s=round(elapsed, 3), timestamp_utc=datetime.now(timezone.utc).isoformat())
    Path("gate0_report.json").write_text(json.dumps({"summary": summary, "details": rows}, indent=2) + "\n", encoding="utf-8")
    write_summary(summary, rows)
    print(json.dumps(summary, indent=2))
    return 0 if summary["verdict"] == "GO" else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

# Report structure

One report per audit, covering every account and tenant in scope. The reader is the person accountable for the estate and, second, the engineers who will fix things. Both must be able to stop after the first page and still know what to do.

Write `REPORT.md` and the companion layered map `SERVICE-NETWORK-MAP.md` (see `references/service-map.md`) next to the combined findings file, then publish as private artifact pages when the tools are available. Plain words: say "anyone on the internet can reach the database port" rather than "ingress 0.0.0.0/0 tcp/5432". Keep identifiers in evidence lines, not in headlines.

```markdown
# Cloud audit: <organization>, <date>

## Summary
Three to six sentences: what was audited, the overall state in one line, the worst
exposure, the biggest continuity risk, and what could not be assessed.

| | Critical | High | Medium | Low |
|---|---|---|---|---|
| <account / subscription> (prod) | n | n | n | n |

## Top risks
The critical and high findings, ranked, at most about ten. Each one:

### 1. <plain-language headline>
- **Where:** account / subscription, region, resource
- **What we saw:** the fact, with the evidence file
- **Why it matters:** the concrete consequence for this business
- **Fix:** the specific change, and anything that could break when making it
- **Effort:** hours / days / project, and who would do it

## What to do, in order
- **This week:** the criticals and any one-line guardrails (block public access, MFA)
- **Next 30 days:** highs and the logging/detection baseline
- **30-90 days:** structural work (network segmentation, single sign-on, backups and
  recovery tests, infrastructure as code)
Each item links to its finding. This section is what feeds a 90-day plan.

## Map (summary — full layered map in `SERVICE-NETWORK-MAP.md`)
- Estate overview: organization / tenant, accounts or subscriptions, environments, regions in use
- Layer 0 (network & trust boundaries) and Layer 1 (service-to-service & data flows) Mermaid diagrams per environment
- Workloads: request paths from entry point to data, with dependencies marked proven or inferred
- Link to `SERVICE-NETWORK-MAP.md` for Layer 2 (per-service function/route/handler diagrams and connection tables) and Layer 3 (cloud ↔ repo reconciliation)
- Entry points table: everything reachable from the internet, with open ports and purpose
- Services in use, by account

## Public footprint
What an outsider can find and reach, across all accounts and clouds:
- Headline counts: public addresses, hostnames, DNS zones and records, registered domains
- Public addresses: what holds each, ports open to the internet, purpose, intended or not
- Public hostnames by kind (load balancers, CDN, API gateways, app services, data endpoints)
- DNS names whose target was not found in any audited account, each marked as
  "in an out-of-scope account (named)" or "takeover candidate"
- Email spoofing posture per domain (SPF, DMARC policy)
- Registered domains: expiry, auto-renew, lock
- Third-party services our names point at
- Whether this is configuration-derived only or confirmed by an outside-in probe (and from where),
  and what is not visible from the cloud accounts (other registrars, other DNS hosts, SaaS)

## Business continuity
Per revenue path: what fails if a host, a zone or a region is lost; what the recovery point and
recovery time would be today, based on evidence; what is not backed up; what cannot be rebuilt.
End with the continuity findings ranked.

## All findings
Table of every finding by severity: title, where, category, status (confirmed / accepted risk),
new since last run. Medium and low can be one line each.

## Changes since the last audit
New, resolved, and still open. Omit on a first run.

## Coverage and limits
What was and was not examined: accounts or subscriptions without access, calls that were denied,
services not collected, findings left unverified and why. State the identity and permissions used
and the collection time.

## Appendix: method
One paragraph: read-only collection through the CLIs, secrets redacted at collection, checks run,
analyst review. Where the evidence is stored.
```

Rules that keep the report honest:
- A headline number that came from a script and was not opened and confirmed is labelled unverified, or left out.
- "No findings" in an area is only written when that area was actually collected; otherwise it is a coverage gap.
- Do not pad the top risks to reach ten, and do not bury an eleventh critical because the list was full.
- Recommendations name the change, not the virtue ("enable GuardDuty in us-east-2 and route findings to #security", not "improve threat detection").

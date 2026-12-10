---
name: cloud-audit
description: Read-only audit of AWS accounts and Azure tenants/subscriptions through the aws and az CLIs, spanning deployed application repositories to produce a layered service and network map. Collects configuration evidence, scans application repos (read-only, secret-safe) to correlate cloud services with their source code, maps boundaries and connections across four layers (network/trust boundaries, service-to-service flows, per-service functions/routes/handlers and their dependencies, and cloud-to-repo drift), builds the public footprint (every public address, hostname, DNS record and domain an outsider can find or reach, with dangling-DNS and email-spoofing risks), runs security and provider best-practice checks, and produces a ranked review with the highest security risks first (no MFA on root or admins, ports open to the internet, public data, missing logging and detection) plus business-continuity gaps and fixes. Use this whenever the user asks to audit, review, assess, map, inventory or baseline a cloud account, subscription or tenant; asks for a layered service and network map showing boundaries and connections of every service and function; asks "what is running in / exposed in / wrong with" an AWS or Azure environment; asks about the public footprint, external attack surface, internet exposure or what an attacker can see from outside; wants a cloud security posture, hardening or best-practice review; wants evidence for a 30/60/90-day plan, SOC 2 or continuity planning; or wants a previous cloud audit re-run or compared. Not for auditing standalone application source code for vulnerabilities or for making changes to cloud resources.
---

# Cloud audit

Produce an evidence-backed picture of a cloud estate and a ranked list of what to fix, without changing anything in it.

The work splits in two on purpose. Scripts do what is identical in every account: call the provider APIs, redact secrets, run the mechanical checks, build the topology model. You do what a script cannot: decide what each thing is for, whether an exposure is real, what breaks the business if it fails, and how to say it so an owner acts. Do not re-implement the scripts by hand and do not skip the judgement.

## Ground rules

These exist because the audit runs against production with real credentials.

- **Read-only, and prove it.** Use only audit identities. For AWS that means a profile listed in the local config or named with the read-only suffix (`-ro` by default); the collector refuses others. For Azure, an `az login` session holding Reader and Security Reader (plus Global Reader in Entra ID). Before collecting, look at what the identity can do (step 1). If it holds write or admin rights, stop and tell the user rather than proceeding carefully: an audit that could have changed things is not an audit, and a mistyped command with admin rights is an outage.
- **Collect through the scripts.** They only issue list/describe/show calls from a fixed manifest, refuse anything that returns data or secrets (secret values, object contents, keys, app settings, logs), and redact secret-looking values before writing. If you need a call the manifest lacks, add it to the manifest so it passes the same guard; do not run ad-hoc `aws` or `az` commands that the guard would refuse.
- **Never read or print secrets (cloud or repo).** Evidence records that a secret exists and where, never its value. When spanning application repositories, never read `.env` files with values, private keys (`*.pem`, `*.key`), `.tfstate`/`.tfvars`, or credential files, and never modify repos or run repo code. If a value slips through redaction, do not repeat it anywhere; note the file path and tell the user it needs rotating.
- **Every claim points at evidence.** A finding names the file and the fact in it. If you could not see something (access denied, service not collected, provider not signed in), say so as a coverage gap. A gap is never reported as a pass.
- **The report is sensitive.** It lists live weaknesses with hostnames and addresses. Keep it local or in a private artifact; do not post contents to chat channels or tickets unless the user asks.

## Workflow

Run directory: `<output_root>/<provider>/<account-or-tenant-id>/<YYYY-MM-DD>/` (`output_root` comes from the local config, default `~/cloud-audit`).

Local config: account names, which is production, profile names and code locations live outside the skill, in `$CLOUD_AUDIT_CONFIG` or `~/.config/cloud-audit/config.json` (shape in `config.example.json`). If there is none, ask the user which accounts are in scope and which is production, and offer to write the file so the next run does not ask again. One run per AWS account, one per Azure tenant.

### 1. Scope and access

Settle which accounts/subscriptions are in scope, which is production, and where the deployed application repositories live (`code_roots` and optional `repos` overrides in local config; ask only if missing — if some repos are not cloned locally, note them as mapping coverage gaps). Then check the identity:

- AWS: `aws sts get-caller-identity --profile <p>`, then `aws iam list-attached-role-policies` and `list-role-policies` for the assumed role (or the user equivalents for an IAM user). Expect ReadOnlyAccess / SecurityAudit / ViewOnlyAccess, ideally with a deny on data reads.
- Azure: `az account show`, then `az role assignment list --assignee <me> --all --include-inherited` (Azure RBAC) and `az rest --method get --url https://graph.microsoft.com/v1.0/me/transitiveMemberOf` (Entra ID directory roles, which RBAC alone does not show). Expect Reader and Security Reader (plus Global Reader in Entra ID) only. If `az account show` fails, the user has to run `az login` themselves; carry on with the other provider meanwhile.

List what is out of reach (accounts with no profile, subscriptions the identity cannot see). Those go in the report as coverage gaps.

### 2. Collect

Script paths below are relative to this skill's directory (use `py -3` or `python` on Windows instead of `python3`).

```bash
python3 scripts/collect_aws.py   --profile <name-ro> --out <run-dir>     # ~2 min per account
python3 scripts/collect_azure.py --out <run-dir>                         # every enabled subscription in the tenant
```

Accounts are independent, so run them in parallel. Read `collect-log.json` afterwards: `problems` lists every call that failed or was denied. Decide for each whether it is an expected permission boundary or a hole in the audit, and carry the holes forward.

### 3. Layered service and network map (cloud + application repos)

First build the cloud topology for each run, then scan the deployed application repositories and correlate them with the cloud services:

```bash
python3 scripts/map_aws.py <run-dir>      # or map_azure.py
python3 scripts/scan_repos.py --runs <run-dir> [<run-dir> ...] --out <output_root>/repo-map-<date>.json
```

`topology.json` is what cloud configuration proves: services in use, networks and subnets (public or private by routing), what sits where, IAM roles/identities, flows the security groups and integrations allow, private links, and every entry point from the internet with the ports open on it. `repo-map.json` adds what the cloud APIs cannot see: every repository's functions, HTTP routes, Lambda/Azure Function handlers, queue/event consumers, scheduled jobs, referenced env var names, outbound SDK/datastore/third-party calls, and how each deployed cloud service correlates to its source code (plus unmatched cloud services and unmatched repos).

Then read `references/service-map.md` and inspect the cited source files in each matched repo to produce **`SERVICE-NETWORK-MAP.md`** (beside `REPORT.md`, or in the run directory for single-account runs) as a four-layer artifact:

- **Layer 0 — Trust & network boundaries:** Estate → Account/Subscription → VPC/VNet → Public/Private/Data subnets, routing (IGW, NAT, endpoints, peering, VPN/ExpressRoute), and security group/NSG boundaries.
- **Layer 1 — Service-to-service & data flows:** Every deployed service in its boundary with upstream callers, downstream services, datastores, queues/topics, secrets, and third-party APIs. Mark every edge as *proven* (cloud config) or *inferred* (with `repo/file:line`).
- **Layer 2 — Inside each service (functions, routes, handlers):** For every deployed service, zoom inside its network and IAM/identity boundary to show each function, route, consumer, or scheduled job, its trigger/auth, and the exact internal services, datastores, and external endpoints it connects to.
- **Layer 3 — Cloud ↔ repo reconciliation:** Deployed services with no matching repo (shadow/hand-built risk), repos not found in the audited estate, and cross-layer boundary issues (over-privileged shared roles, unauthenticated routes, flat-tier SG mismatches, undocumented third-party egress) to carry into Step 6 (`review.json` → `added`).

### 4. Public footprint

```bash
python3 scripts/footprint.py <run-dir> <run-dir> ... --out <output_root>/footprint-<date>.json
```

Pass every run directory of the audit in one call. DNS in one account routinely points at a load balancer, CDN or app in another account or the other cloud, so ownership only resolves across the whole set.

The map in step 3 is the view from inside. This is the view from outside: what an attacker enumerates before touching anything. `footprint.json` lists every public address with what holds it and which ports the rules open; every provider-assigned public hostname; every public DNS record with its target classified as ours, third-party or unresolved; registered domains with expiry and renewal; and SPF/DMARC posture per zone. `footprint-findings.json` feeds the ranking in step 7.

Your part:
- **Resolve the unresolved.** Each DNS name pointing at a cloud resource not found in any audited account is either in an account that was out of scope (say which, and list it as a coverage gap) or a subdomain-takeover candidate. Do not report these as takeovers until the target is shown not to exist; do not dismiss them because "it's probably the other account".
- **Judge the open ports** on each public address against what the host is for.
- **Read the third-party list** as a vendor inventory: each is a service that can serve content or mail under the company's name.
- **Note what is missing.** Domains registered elsewhere, DNS hosted outside these accounts, and SaaS that never touches the cloud accounts are not visible here. Ask the user where else domains and DNS live.

This footprint is derived from configuration: it shows what is declared public, which is not proof of what answers. `--probe` adds an outside-in check from this machine (resolve each name, connect to each TCP port the rules open, read the TLS certificate), and settles whether an unresolved target still exists. It sends traffic to production systems, so run it only after the user says to, and say in the report where the probe ran from. Looking the company's names up in outside services (certificate transparency logs, internet scan databases) would find assets these accounts do not know about, but it sends company names to third parties: offer it, and do it only if the user asks.

### 5. Baseline checks

```bash
python3 scripts/check_aws.py <run-dir>    # or check_azure.py
```

`findings.json` holds candidates. Each has a starting severity that assumes the worst plausible context, the evidence file, why it matters and the fix. On Azure it also imports Microsoft Defender for Cloud's unhealthy assessments.

### 6. Analyst pass

This step is where the audit earns its keep. Read `references/aws-review.md` or `references/azure-review.md` for the provider, then:

1. **Confirm every critical and high** against the raw evidence file. Open it; do not trust the summary line. Check that the exposure is real end to end: an open security group matters when something is attached, has a public address and listens on that port.
2. **Adjust severity for context** using `references/severity.md`. A port open to the world on a public mail relay is the service working; the same rule on a database is an emergency. Production outranks non-production. Record why you moved it.
3. **Add what scripts cannot see**: architecture and continuity problems that only appear when you look at the whole (one flat network, a single instance everything depends on, no path to rebuild, cross-account trust nobody owns, a control that exists but is pointed nowhere). The review references list what to look for.
4. **Mark false positives** with the reason, rather than deleting them, so the next run does not rediscover them.

Record all of it in `<run-dir>/review.json` (format in the header of `scripts/summarize.py`). Leaving the script output untouched keeps re-runs comparable and shows a reader exactly what judgement changed.

### 7. Rank

```bash
python3 scripts/summarize.py <run-dir> [<run-dir> ...] --out <output_root>/combined-<date>.json
```

This applies the review, ranks across every account given (severity, then production first, then identity → network → data → logging → continuity → hygiene) and reports what is new or resolved since the previous run. If it says critical or high findings are still unverified, go back to step 6; an unverified critical in the final report undermines everything else in it.

### 8. Report and artifacts

Follow `references/report.md` for `REPORT.md` and `references/service-map.md` for `SERVICE-NETWORK-MAP.md`. Write both beside the combined file (embedding Layer 0/1 diagrams in `REPORT.md` and linking to `SERVICE-NETWORK-MAP.md` for the full Layer 2 per-service function maps and Layer 3 cloud↔repo reconciliation). When private artifact/publishing tools are available, publish them as private pages and give the user the links. Lead `REPORT.md` with the top risks and what to do this week; the full inventory is reference material and goes last.

Finish by telling the user, in a few lines: the three to five things that matter most, what could not be assessed (including any deployed services whose repos were unavailable), and where the files (`REPORT.md`, `SERVICE-NETWORK-MAP.md`) are.

## When only part of this is wanted

- "What's exposed to the internet?" or "what is our public footprint?" → steps 1-4, answer from `footprint.json` and `entry_points`, verify the worst ones.
- "Re-run the audit" → new dated run directory; step 7 produces the diff. Lead the report with what changed.
- "Just map it" / "Build the service and network map" → steps 1-3, delivering `SERVICE-NETWORK-MAP.md`.
- Evidence already collected (a run directory is given) → start at step 3.

## Files

- `scripts/collect_*.py`, `scripts/manifests/*.txt`: collectors and the lists of calls they make. Add a service by adding a manifest line.
- `scripts/check_*.py`: baseline checks; the catalog at the top of each holds the why and fix text.
- `scripts/footprint.py`: public footprint across all runs, with an optional outside-in probe.
- `scripts/map_*.py`, `scripts/scan_repos.py`, `scripts/summarize.py`, `scripts/scrub.py`, `scripts/common.py`.
- `references/service-map.md`: structure and Mermaid conventions for the four-layer `SERVICE-NETWORK-MAP.md` artifact. Read before step 3.
- `references/severity.md`: how to rank. Read before step 6.
- `references/aws-review.md`, `references/azure-review.md`: what to examine by hand, per provider. Read the one you need.
- `references/report.md`: report structure.
- `config.example.json`: shape of the local config (accounts, environments, profiles, code roots and optional repo-to-service mappings). The real one never lives in the skill.

Known limits: the Azure collector and checks were written from the `az` output shapes and tested against a synthetic fixture, not yet a live tenant, so on first live use treat field-name misses as likely and fix them. Control IDs in `ref` fields are from memory; confirm before quoting to an auditor. Neither provider's checks cover Kubernetes in-cluster RBAC/NetworkPolicies or OS-level host hardening; function-level mapping in Layer 2 requires access to the deployed application repositories (services without repos are reported as unmapped gaps).

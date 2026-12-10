# cloud-audit

An agent skill for read-only audits of AWS accounts and Azure tenants. It collects configuration through the `aws` and `az` CLIs, scans deployed application repositories (read-only, secret-safe) to build a four-layer service and network map (`SERVICE-NETWORK-MAP.md`, from network/trust boundaries down to every function inside every service), builds the public footprint, runs security and best-practice checks, and produces a ranked review with the highest risks first.

The skill splits the work: scripts do what is the same in every account (collect, redact, check, map), and the agent does the judgement (what each thing is for, whether an exposure is real, how to rank and explain it). `SKILL.md` is the workflow.

## Requirements

- Python 3.9+ (standard library only)
- AWS CLI v2 and/or Azure CLI, signed in with a read-only identity
- An agent that loads skills (the repo's `install.sh` / `install.ps1` links `skills/*` into `~/.claude/skills/` and `~/.agents/skills/`)

## Access to set up first

**AWS, per account:** a role with the AWS-managed `ReadOnlyAccess` (or `SecurityAudit` plus `ViewOnlyAccess`) and, recommended, an inline deny on data reads so the audit identity can see configuration but not contents:

```json
{"Version": "2012-10-17", "Statement": [{"Effect": "Deny", "Resource": "*", "Action": [
  "s3:GetObject", "secretsmanager:GetSecretValue", "ssm:GetParameter*", "kms:Decrypt",
  "dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query", "dynamodb:Scan",
  "rds-data:*", "athena:GetQueryResults", "logs:GetLogEvents", "logs:FilterLogEvents",
  "ec2:GetPasswordData"]}]}
```

Name the CLI profile with a `-ro` suffix, or list it in the local config. The collector refuses other profiles.

**Azure:** `Reader` and `Security Reader` at the tenant root management group, plus `Global Reader` in Entra ID for the identity checks. Then `az login`.

## Local config

Account names, which account is production, and profile names stay out of this repository. Copy `config.example.json` to `~/.config/cloud-audit/config.json` (or point `CLOUD_AUDIT_CONFIG` at a file) and fill it in. Without it the skill still runs; ranking just cannot put production first.

## Running the scripts directly

```bash
python3 scripts/collect_aws.py --profile acme-prod-ro --out ~/cloud-audit/aws/111111111111/2026-01-15
python3 scripts/map_aws.py    ~/cloud-audit/aws/111111111111/2026-01-15
python3 scripts/scan_repos.py --runs ~/cloud-audit/aws/*/2026-01-15 ~/cloud-audit/azure/*/2026-01-15 --out ~/cloud-audit/repo-map-2026-01-15.json
python3 scripts/check_aws.py  ~/cloud-audit/aws/111111111111/2026-01-15
python3 scripts/footprint.py  ~/cloud-audit/aws/*/2026-01-15 ~/cloud-audit/azure/*/2026-01-15
python3 scripts/summarize.py  ~/cloud-audit/aws/*/2026-01-15 ~/cloud-audit/azure/*/2026-01-15
```

`collect_azure.py`, `map_azure.py` and `check_azure.py` work the same way for a tenant.

## Safety model

- Collectors issue only list/describe/show calls from the manifests in `scripts/manifests/`, and refuse operations that return data or secrets.
- Every response is passed through `scripts/scrub.py`, which redacts secret-looking values (environment variables, user data, stack parameters, app settings) before anything is written.
- Calls that fail or are denied are recorded in `collect-log.json` and reported as coverage gaps.
- `footprint.py --probe` is the only thing that sends traffic to the audited systems (DNS lookups, TCP connects to ports the rules already open, TLS handshakes). It is off unless asked for.

The evidence directory and the report describe live weaknesses. Treat them as sensitive and keep them out of version control.

## Limits

- The Azure collector, checks and map were written from the `az` output shapes and tested against the synthetic fixture in `evals/`, not a live tenant. Expect to fix field names on first use.
- Control IDs in finding `ref` fields (AWS Security Hub, Microsoft Cloud Security Benchmark) are indicative; confirm before quoting to an auditor.
- Not covered: Kubernetes workloads, application-level authorization, anything inside a host.
- The findings are candidates until a reviewer confirms them against the evidence. This is an aid to an audit, not a certification.

## Tests

Unit tests cover secret redaction, CLI read-only guards, timestamp math, and the offline Azure fixture pipeline:

```bash
python3 -m unittest discover -s scripts -p "test_*.py" -v
```

`evals/` holds three cases in the layout `claude plugin eval` reads. `reviews-collected-azure-evidence` runs offline against the fixture. The other two name example AWS profiles (`acme-dev-ro`, `acme-prod-admin`); substitute real ones to run them.

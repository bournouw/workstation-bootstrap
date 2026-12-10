# Layered service and network map (`SERVICE-NETWORK-MAP.md`)

A list of cloud resources is not a system map, and a single flat diagram becomes unreadable above ten boxes. Build `SERVICE-NETWORK-MAP.md` as a standalone companion artifact to `REPORT.md`, structured in **four explicit layers** from the outside network perimeter down to every function inside every deployed service.

Inputs:
- `topology.json` from each audited run directory (`map_aws.py` / `map_azure.py`)
- `repo-map.json` from `scan_repos.py` across the deployed application repositories
- Targeted reads of the application source files cited by `repo-map.json` to confirm auth, internal calls, and data access (never reading `.env` values or secret files)

## Provenance and edge notation

Every connection in both diagrams and tables must state how it is known:
- **Solid arrow (`-->`) + `[proven]`**: backed by cloud configuration (load balancer target group, API Gateway integration, Lambda event source mapping, SNS/EventBridge target, VPC peering, private endpoint, security group / NSG rule).
- **Dashed arrow (`-.->`) + `[inferred: <repo>/<file>:<line>]`**: backed by application code, IaC, or environment-variable names (HTTP/gRPC client call, SDK call to S3/SQS/DynamoDB/Service Bus/Key Vault, DB driver connection).
- **Unmapped / unknown**: mark explicitly as `[unmapped — no repo in scope]` or `[coverage gap]`; never invent connections.

## Mermaid rules (keep diagrams readable and valid)

- Use `flowchart TB` for nested boundaries (Layer 0, Layer 2) and `flowchart LR` or `TB` for service flows (Layer 1).
- Quote every node label containing punctuation, slashes, colons, or parentheses: `svc_pay["payments-api (ECS, private)"]`.
- Use short ASCII node IDs (`vpc_prod`, `sub_priv_a`, `fn_checkout`) without spaces or slashes.
- Split large estates into one Layer 0/1 diagram per account or environment, and one Layer 2 diagram per deployed service, rather than cramming everything into one unreadable graph.

---

## Artifact structure

```markdown
# Layered service and network map: <organization>, <date>

## Coverage and inputs
- Cloud runs included (accounts / subscriptions, regions, collection timestamps)
- Repositories scanned (`code_roots` / `repos` from local config, repo count, commit/branch if relevant)
- Services with no matching repository (carried into Layer 3 as coverage / shadow-service gaps)

---

## Layer 0: Trust and network boundaries (macro view)

One diagram per environment (production first) showing the concentric boundaries:
1. **External**: Internet, public DNS / CDN / WAF, external SaaS & third-party APIs
2. **Account / Subscription & Identity boundary**: AWS Account / Azure Subscription, cross-account roles or tenant trust
3. **VPC / VNet & Routing boundary**: CIDRs, Internet Gateway, NAT Gateways, VPC / Private Endpoints, Peering, Transit Gateway, VPN / ExpressRoute
4. **Subnet & Firewall boundary**: Public vs. Private vs. Data/Isolated subnets (with CIDRs), Security Groups / NSGs attached at each tier

```mermaid
flowchart TB
  inet(["Internet"])
  tp(["Third-party APIs (Stripe, Twilio)"])

  subgraph acct["Account: Prod (111111111111, us-east-2)"]
    subgraph vpc["VPC: prod-vpc (10.0.0.0/16)"]
      subgraph pub["Public Subnets (10.0.1.0/24, 10.0.2.0/24) — IGW"]
        alb["ALB: public-alb (HTTPS/443)"]
        nat["NAT Gateway"]
      end
      subgraph priv["Private App Subnets (10.0.10.0/24, 10.0.11.0/24) — via NAT"]
        ecs_api["ECS: orders-api (sg-app)"]
        fn_hook["Lambda: billing-webhook (sg-fn)"]
      end
      subgraph data["Isolated Data Subnets (10.0.20.0/24, 10.0.21.0/24)"]
        rds[("RDS Postgres: orders-db (sg-db, 5432)")]
        redis[("ElastiCache Redis (sg-cache, 6379)")]
      end
      vpce["VPC Endpoints: S3, Secrets Manager"]
    end
    sqs[["SQS: orders-events"]]
    s3[("S3: orders-exports")]
  end

  inet -->|"HTTPS/443 [proven]"| alb
  alb -->|"HTTP/8080 [proven]"| ecs_api
  ecs_api -.->|"TCP/5432 [inferred: orders-api/db.py:18]"| rds
  ecs_api -.->|"TCP/6379 [inferred: orders-api/cache.py:9]"| redis
  ecs_api -.->|"SQS SendMessage [inferred: orders-api/events.py:44]"| sqs
  ecs_api -->|"NAT egress [proven]"| nat -->|"HTTPS/443 [inferred: orders-api/pay.py:31]"| tp
  sqs -->|"Event Source Mapping [proven]"| fn_hook
  fn_hook -.->|"S3 PutObject via VPCE [inferred: billing/export.py:62]"| vpce --> s3
```

Follow with a concise **Boundary table**: VPC/VNet, subnet, CIDR, public/private, attached NSG/SGs, NAT/endpoints, and what sits inside it.

---

## Layer 1: Service-to-service and data dependencies

Shows every deployed workload/service (across accounts and clouds) as a single node inside its trust boundary, with every upstream caller, downstream service, datastore, queue/topic, secret store, and external API.

- Include a **Mermaid service graph** (`flowchart LR`) grouped by environment / trust boundary.
- Include a **Service connection matrix** table:

| From (service / entry) | To (service / store / external) | Protocol / mechanism | Auth / identity | Boundary crossed | Provenance |
|---|---|---|---|---|---|
| `public-alb` | `ecs:orders-api` | HTTP/8080 | SG `sg-alb -> sg-app` | Public → Private | proven (`topology.json`) |
| `ecs:orders-api` | `rds:orders-db` | Postgres/5432 | DB creds (Secrets Manager) | App → Data | inferred (`orders-api/db.py:18`) |
| `ecs:orders-api` | `api.stripe.com` | HTTPS/443 | API key (`STRIPE_KEY`) | Private → Internet | inferred (`orders-api/pay.py:31`) |

---

## Layer 2: Inside each service (functions, routes, and handlers)

Create **one subsection per deployed service** (ordered by exposure and production criticality). For each service:

1. **Header metadata**: Cloud resource ID, account/subscription, region, network placement (VPC/VNet, subnet, SGs/NSGs), runtime identity (IAM task/execution role or Managed Identity), matched repository (`path` + match basis).
2. **Mermaid diagram scoped to the service boundary**: show the service's outer boundary (auth/gateway + network + runtime role), every function/route/consumer/scheduled job *inside* it, internal helper/shared boundaries where meaningful, and the exact outbound targets each function reaches.
3. **Function & connection table**:

| Function / route / job | Trigger & auth | Inbound callers | Outbound calls & stores | Evidence (`repo:file:line`) |
|---|---|---|---|---|
| `POST /v1/orders` (`create_order`) | ALB → JWT middleware | Web frontend | `rds:orders-db` (RW), `sqs:orders-events` (Send) | `orders-api/routes/orders.py:24` |
| `POST /webhooks/stripe` (`stripe_hook`) | ALB → HMAC signature check | Stripe | `rds:orders-db` (RW), `api.stripe.com` (GET) | `orders-api/routes/webhooks.py:12` |
| `export_daily` (scheduled job) | EventBridge cron | AWS EventBridge | `rds:orders-db` (RO), `s3:orders-exports` (Put) | `orders-api/jobs/export.py:8` |

When a service has dozens of CRUD routes that all share the same auth middleware and datastore, group identical CRUD endpoints cleanly (e.g. `GET/POST/PATCH /v1/items/*`) while ALWAYS listing separately:
- Any unauthenticated or differently authenticated route (webhooks, healthchecks, admin endpoints, legacy paths)
- Any function touching secrets, payments, PII, admin actions, or external third-party APIs
- Any async worker, queue/topic consumer, stream processor, or scheduled job
- Every distinct Lambda function or Azure Function inside a serverless repo

---

## Layer 3: Cloud ↔ repo reconciliation and boundary findings

1. **Deployed services with no matching repository**: name, account, region, exposure. Flag as a continuity and ownership risk (cannot be rebuilt or audited at the code level).
2. **Repositories not matched to any deployed service**: note whether they are libraries, dead/retired services, or deployed in an out-of-scope account/region.
3. **Cross-layer boundary findings** (carry each real finding into `review.json` under `added` so it ranks in `REPORT.md`):
   - Public route or webhook missing authentication / authorizer at both gateway and code level
   - Over-privileged shared IAM role / Managed Identity (e.g., a single role granting all functions write access to every bucket/table)
   - Network boundary mismatch (e.g., SG/NSG allows all-to-all across tiers even though only one service calls the DB)
   - Undocumented third-party egress or cross-account/cross-cloud call discovered in code
   - Environment variable present in cloud config (`topology.json`) not referenced in code (stale secret/config), or secret-looking env var read from plain env instead of a secret store
```

## When repositories are unavailable or partial

If `code_roots` is empty or some repos are not cloned locally:
- Still produce Layers 0 and 1 completely from `topology.json` (and API Gateway routes / Lambda handlers / ECS container definitions).
- For services without local repos, list them explicitly in Layer 2 as `[repo not available — cloud config only]` and in Layer 3 as a coverage gap so the reader knows which services were mapped to the function level and which were mapped only to the service boundary.

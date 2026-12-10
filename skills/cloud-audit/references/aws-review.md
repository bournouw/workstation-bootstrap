# AWS: what to examine by hand

The scripts cover the mechanical controls. These are the questions that need a person looking at the whole. For each, the evidence file is under `<run-dir>/raw/` or `detail/`; `topology.json` is the fastest way in.

## Confirming the criticals and highs
- **Root and admin MFA**: `raw/global/iam-summary.json` (`AccountMFAEnabled`), `iam-credential-report.csv` (per-user `mfa_active`, `password_enabled`, key ages and last use). A user listed as admin without MFA: confirm they are an admin by the path the script names (group, attached policy, inline) in `iam-auth-details.json`. Service users with no password are a key-age question, not an MFA one.
- **Open security groups**: `raw/<region>/ec2-sgs.json` for the rule, `ec2-enis.json` for what the group is attached to and whether that interface has a public address. Then ask what listens there: instance name and role, load balancer, task. An open rule on a group attached only to a load balancer on 443 is the front door.
- **No CloudTrail**: an organization trail created in the management account is the usual reason a member account shows none. Check the management account's run before reporting this as missing. If no organization trail exists, it is real.
- **Public buckets**: `detail/global/s3/<bucket>.json`. Read the policy statement: public read of a static-site bucket behind CloudFront is different from public read of a bucket named for exports or backups. Check whether Block Public Access neutralizes it.
- **Old access keys**: last-used date and service tell you whether it is dead (delete) or load-bearing (migrate to a role, then rotate).

## Identity and trust
- Who can administer the account, in total: users, roles, and everyone who can assume those roles. Trust policies in `iam-auth-details.json` (`AssumeRolePolicyDocument`).
- Every principal outside the account in a trust policy or resource policy: which vendor, is it still in use, is there an ExternalId.
- Roles used by compute (instance profiles, task roles, Lambda roles): any with `*:*`, `iam:*`, `sts:AssumeRole` on `*`, or `s3:*` on `*`? A compromised workload inherits its role.
- Is there single sign-on, or per-account IAM users? How does a leaver lose access?
- Organization: service control policies, delegated admins, whether accounts sit in organizational units. Is the management account used for workloads (it should not be)?
- CI/CD: OIDC providers (`iam-oidc.json`) and the conditions on roles they can assume; a missing `sub` condition lets any repository in the Git host assume the role.

## Network and exposure
- For each entry in `entry_points`: what is it, who should reach it, is the open port set the intended one, and what sits behind it.
- Public subnets holding things that do not need public addresses (databases, internal services, caches).
- Flat networks: one security group shared by unrelated tiers, self-referencing all-port rules, the default group in use. State what an attacker on one host can then reach.
- Egress: is outbound unrestricted everywhere? NAT or public addresses? Any VPC endpoints?
- Connections to other networks: peering, transit gateway, VPN, Direct Connect; what CIDRs, and are the route tables and security groups scoped or wide open across the link.
- Stopped or orphaned resources with public addresses or open rules, old "test" VPCs, unused Elastic IPs: attack surface and cost with no owner.
- DNS records (`detail/global/route53/`) pointing at addresses or load balancers that no longer exist (subdomain takeover).

## Data
- Where customer and regulated data lives (databases, buckets, tables, queues) and, for each: encrypted, backed up, public or private, who can read it.
- Secrets: in Secrets Manager / Parameter Store, or in plain environment variables and user data (the script reports variable names). Rotation.
- Snapshots and images shared outside the account.

## Logging and detection
- If an attacker used a stolen admin key last month, what record exists and where? Could that same attacker delete it?
- CloudTrail data events for the sensitive buckets, flow logs, load balancer and CloudFront access logs, log retention (`log-groups.json`: groups with no retention are kept forever at cost, groups with days are gone by the time you need them).
- GuardDuty findings routed to anyone? Alarms (`cw-alarms.json`): do any cover security events (root sign-in, policy changes) or availability?

## Continuity
- For each revenue path traced in the map: which single instance, zone, database, cache or third party stops it? Use `running_instances_by_az`, load balancer subnets and target health, database `multi_az`, cache failover.
- Can each stateful resource be restored, and has anyone tried? Backups (`backup-*.json`, RDS retention, snapshots by volume), their age, whether they leave the account or region.
- Can each stateless resource be rebuilt? Is it in infrastructure as code (CloudFormation stacks, tags from Terraform), from a launch template or auto scaling group, or a hand-built server?
- Capacity and limits: fixed-size fleets with no scaling, a single NAT gateway, certificates near expiry, deprecated runtimes and engine versions approaching end of support.
- What is shared between production and non-production that would take both down or let a non-production mistake reach production.

## Provider best practice
- Tagging (owner, environment) present enough to know who to ask?
- Cost signals that are also risk signals: unattached volumes, idle load balancers, stopped instances kept for months.
- Managed services run in unsupported configurations (public RDS, single-node clusters in production, EC2 where a managed service is the norm) and whether that is deliberate.

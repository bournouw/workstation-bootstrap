# Azure: what to examine by hand

Azure differs from AWS in one way that shapes the whole review: identity lives in the tenant (Entra ID), above every subscription. A tenant admin can elevate into all subscriptions, so the identity section is about the tenant and comes first.

Evidence is under `<run-dir>/raw/tenant/` (Entra, management groups), `raw/<subscription-id>/` and `detail/<subscription-id>/`.

## Confirming the criticals and highs
- **No tenant-wide MFA**: `raw/tenant/entra/security-defaults.json` and `ca-policies.json`. Read each enabled policy: who it includes and excludes, which apps, and the grant control. Policies in report-only mode enforce nothing. A policy that requires MFA for admins only leaves every other user on a password. Check the exclusions: a large exclusion group is a hole.
- **Admins without MFA registered**: `mfa-registration.json`. Break-glass accounts are deliberately excluded from Conditional Access but should still have a strong method; confirm which accounts these are with the user.
- **Open NSG rules**: `raw/<sub>/nsgs.json` for the rule and its priority (a higher-priority deny may override it), `nics.json` and `public-ips.json` for whether anything behind it is reachable. An NSG on a subnet behind an Application Gateway is reached through the gateway, not directly.
- **Open SQL firewall**: `detail/<sub>/sql/firewall-<server>.json`. 0.0.0.0 to 0.0.0.0 is "allow Azure services" (every Azure customer); 0.0.0.0 to 255.255.255.255 is the internet.
- **Public containers**: `detail/<sub>/storage/containers-<account>.json`; judge by container name and purpose.
- **Defender findings** (source `defender`): Defender's severity is generic. Re-rank using `severity.md`, merge duplicates of our own findings, and drop ones that are "not applicable" in practice.

## Identity (tenant)
- Global Administrators and other privileged roles (`directory-roles.json`): how many, are they day-to-day accounts, are any guests or service principals. Is Privileged Identity Management in use (`role-eligibility.json`; a denied call here usually means no P2 licence or missing reader role, which is itself worth stating).
- Conditional Access as a set: MFA for all, legacy auth blocked, admin portals protected, risky sign-ins handled, device requirements. Named locations treated as trusted (a wide "office" range is an MFA bypass).
- App registrations and enterprise apps: client secrets and their lifetimes, apps with high-privilege Graph permissions, multi-tenant apps. User consent settings.
- Guests: how many, who can invite, any with roles.
- On-premises sync: if Entra Connect is present, a compromise of on-prem Active Directory reaches the cloud, and synced accounts should not hold Global Administrator.

## Access (subscriptions)
- Role assignments at management-group and subscription scope (`role-assignments*.json`): Owners, User Access Administrators, Contributors. Assigned to groups or individuals? Any orphaned (principal deleted)?
- Service principals and managed identities with broad roles: what deploys with them, and where is the credential kept.
- Management group structure and where policy is assigned; whether production and non-production are separated at all.

## Network and exposure
- Each entry in `entry_points`: purpose, intended audience, what is behind it. App Services and Function Apps are public by default; confirm which are meant to be.
- PaaS services reachable from any network (storage, SQL, Key Vault, Cosmos, Redis, Service Bus) versus private endpoints. For a continuity-sensitive data service, public access plus a key is the common weak pattern.
- Hub-and-spoke or flat: peerings, forwarded traffic, gateway transit, user-defined routes through a firewall or straight out.
- Hybrid links: VPN gateways, ExpressRoute, and what on-premises ranges can reach.
- Subnets without NSGs; NSGs with broad allow rules between tiers.

## Data
- Storage accounts: public access, shared-key use, network rules, soft delete and versioning, replication SKU (LRS keeps all copies in one datacenter).
- Databases: authentication (Entra-only or SQL logins), auditing, firewall, backup retention and geo-redundancy, zone redundancy.
- Key Vaults: purge protection, permission model, who can read secrets, logging. App settings holding secrets instead of Key Vault references (we do not read app settings; infer from configuration and ask).

## Logging and detection
- Activity Log export per subscription (`diag-subscription.json`), Entra sign-in and audit log export (tenant diagnostic settings; if not collected, ask), resource logs on Key Vault, SQL, storage, gateways.
- One central Log Analytics workspace or many? Retention? Is anything alerting from it (`activity-alerts.json`)?
- Defender plans on for production resource types; secure score as a headline, not a finding.

## Continuity
- For each workload: zones or availability sets, single VMs, App Service plan instance count and tier, database redundancy, paired-region strategy if any.
- Backup: Recovery Services vaults, which VMs and databases are protected (`detail/<sub>/backup/`), soft delete and immutability on the vault, cross-region restore.
- Rebuild: resources deployed by template or pipeline versus by hand (deployment history, tags). Resource locks on the few things that must not be deleted.
- Dependencies across clouds (an AWS service calling an Azure database or the reverse): the link, its credentials and what happens when it drops.

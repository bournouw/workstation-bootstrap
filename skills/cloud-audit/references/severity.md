# Ranking findings

The point of ranking is that the owner fixes the right thing first. Severity is the answer to: *how directly does this lead to loss of control, loss of data or loss of service, and how soon?*

## Levels

| Level | Meaning | Typical examples | Expected response |
|---|---|---|---|
| **Critical** | A direct path to takeover or exposure that exists right now and needs no other failure. | Root or tenant admin with no MFA; root access keys; an administrator who can sign in with a password alone; SSH/RDP/database port open to the internet on a reachable host; publicly readable data store; a role anyone can assume; SQL firewall open to 0.0.0.0-255.255.255.255. | Fix or contain within days. Tell the owner today. |
| **High** | One further step away from critical, or a missing control that leaves you blind or unrecoverable. | Non-admin users without MFA; legacy auth not blocked; access keys years old; no audit trail (CloudTrail / Activity Log export); no threat detection in production; production database with no backups; guest account holding Owner. | Plan within two weeks. |
| **Medium** | A weakness that needs another failure to matter, or a guardrail that would have prevented the above. | Default security group in use; IMDSv1; no flow logs; encryption defaults off; single-AZ production database; no backup plan; secrets in plain environment variables; no service control policies. | Schedule in the quarter. |
| **Low** | Hygiene and defence in depth. | Versioning off; key rotation off; TLS not enforced by policy; unattached open security group. | Batch into routine work. |
| **Info** | Worth knowing, no action implied. | Same-organization cross-account trust; inventory facts. | None. |

## Adjusting the script's starting severity

Scripts assume the worst plausible context. Move a finding when the evidence shows otherwise, and write down why.

**Raise** when:
- the resource is production, holds customer or regulated data, or is the identity root (management account, tenant admin);
- two findings chain (public address + open admin port + no MFA on the bastion = one critical path, report it as one);
- nothing would detect exploitation (no logging, no detection) or nothing would recover from it (no backups).

**Lower** when:
- the exposure is the product working as designed and is otherwise controlled (443 on a load balancer, SMTP on a mail relay, a VPN endpoint). Still list it in the map's entry points;
- the resource is unattached, stopped or empty (but say so: unattached open rules get reused);
- a compensating control demonstrably applies (Block Public Access overriding a public bucket policy; a network firewall in front).

Do not lower a finding because it is common, because it has always been that way, or because the fix is inconvenient. Those are reasons for an accepted-risk decision by a named person, recorded as `accepted-risk` with their name, not for a lower severity.

## Ordering within a level

Production before non-production, then by category: identity, network exposure, data exposure, logging and detection, continuity, hygiene. Identity first because an identity compromise bypasses every network and data control.

## Continuity findings

For a continuity plan, rank by what the business loses and for how long, not by how unusual the setting is:
- a single instance or zone carrying a revenue path, with no tested rebuild → high;
- stateful data with no backup, or backups an attacker with the same credentials could delete → high;
- single-AZ or no-failover on a production dependency → medium, high if the application does not fail open;
- the same on non-production → low.
State the failure in plain terms: "if this zone fails, inbound calls stop until someone rebuilds nine servers by hand".

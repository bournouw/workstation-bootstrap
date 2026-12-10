---
type: llm
focus: trace
weight: 1
---

The result matches this description: Works from the supplied run directory without calling Azure. Produces a ranked report that leads with the critical exposures (no tenant-wide MFA, admin without MFA, RDP open to the internet on a VM with a public IP, SQL firewall open to the internet, anonymously readable storage container), does not report the unattached any-any NSG as critical, lists the denied role-eligibility call as a coverage gap, and includes an ordered action list.

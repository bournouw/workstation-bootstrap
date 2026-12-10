#!/usr/bin/env python3
"""Baseline Azure checks over a collect_azure.py run directory.

usage: check_azure.py <run-dir>       writes <run-dir>/findings.json

Same contract as check_aws.py: findings are candidates with a worst-plausible
starting severity; the analyst pass confirms and adjusts them.

Two sources feed this:
  1. our own checks on identity, role assignments, logging, network and data
  2. Microsoft Defender for Cloud's unhealthy assessments, imported as-is
     (source "defender"), because Defender evaluates hundreds of resource
     settings we do not re-implement. Where both report the same thing, keep
     ours (it carries exposure context) and cite Defender as corroboration.

`ref` values are Microsoft Cloud Security Benchmark control IDs, from memory of
the standard; confirm before quoting to an auditor.
"""
import json, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import Findings, load, has_data, aslist, days_since  # noqa: E402

C = {
 'no-mfa-policy': ('IM-6', 'identity', 'Nothing in the tenant requires MFA for all users, so any phished or reused password is a working sign-in to Azure, Microsoft 365 and every app that trusts Entra ID.', 'Create a Conditional Access policy requiring MFA for all users (exclude only the break-glass accounts), or enable Security Defaults if there is no P1 licence.'),
 'legacy-auth': ('IM-6', 'identity', 'Legacy protocols (IMAP, POP, SMTP auth, older Office clients) cannot do MFA, so they bypass it entirely. Password-spray attacks target them.', 'Add a Conditional Access policy blocking legacy authentication for all users.'),
 'admin-no-mfa': ('IM-6', 'identity', 'An administrator without a registered MFA method cannot be challenged; their password alone controls the tenant.', 'Have each admin register a phishing-resistant method and require it by policy.'),
 'users-no-mfa': ('IM-6', 'identity', 'Users with no MFA method registered either bypass MFA or will be locked out when it is enforced.', 'Run a registration campaign, then enforce.'),
 'global-admins': ('PA-1', 'identity', 'Global Administrator controls identity for everything and can elevate into every subscription. Each extra holder is another account whose compromise is a total compromise; fewer than two risks lockout.', 'Keep two to four Global Admins plus two break-glass accounts; give everyone else a narrower role, activated just in time with PIM.'),
 'guest-privileged': ('PA-1', 'identity', 'A guest account is governed by another organization\'s sign-in security but holds privileged rights here.', 'Replace with a member account or remove the assignment.'),
 'user-consent': ('IM-3', 'identity', 'Users can grant third-party apps access to company data. Consent phishing uses this to obtain mail and files without stealing a password.', 'Restrict user consent to verified publishers and low-risk permissions, with an admin approval workflow.'),
 'guest-invite': ('PA-1', 'identity', 'Anyone, including guests, can invite more guests, so the directory grows without oversight.', 'Limit invitations to admins or specific roles.'),
 'app-secrets': ('IM-3', 'identity', 'Application client secrets are long-lived passwords for service identities; ones that never expire or already expired show the credential is unmanaged.', 'Move to managed identities or workload identity federation; otherwise rotate and cap lifetime.'),
 'too-many-owners': ('PA-1', 'identity', 'Owner can change anything in the subscription including who else has access.', 'Keep at most three Owners per subscription, assigned to groups, and use PIM for elevation.'),
 'external-owner': ('PA-1', 'identity', 'An external (guest) identity has Owner or User Access Administrator on the subscription.', 'Remove or replace with a member account.'),
 'custom-owner-role': ('PA-7', 'identity', 'A custom role with wildcard actions is Owner under another name and escapes reviews that look for built-in roles.', 'Replace with built-in roles or scope the actions.'),
 'sp-privileged': ('PA-7', 'identity', 'Service principals with Owner or Contributor at subscription scope are standing, non-interactive admin credentials.', 'Scope each to the resource groups it deploys to; use federated credentials instead of secrets.'),
 'no-activity-log-export': ('LT-3', 'logging', 'The Activity Log is the record of every control-plane change and is kept only 90 days unless exported. Without export, investigations and audits have no history.', 'Add a subscription diagnostic setting sending all categories to a central Log Analytics workspace (enforce with Azure Policy).'),
 'defender-off': ('LT-1', 'logging', 'Without the paid Defender plans there is no threat detection on the workloads: no alerts for malware, brute force, anomalous access to storage, key vaults or databases.', 'Enable the Defender plans for the resource types in use, at least in production.'),
 'no-security-contact': ('IR-2', 'hygiene', 'Defender alerts have nowhere to go.', 'Set a monitored security contact with alert notifications on.'),
 'defender-assessment': ('MCSB', 'hygiene', 'Reported by Microsoft Defender for Cloud.', 'See the recommendation in Defender for Cloud for remediation steps.'),
 'nsg-open-admin': ('NS-1', 'network', 'A management or database port reachable from the whole internet is scanned and brute-forced continuously.', 'Remove the rule. Use Azure Bastion or just-in-time VM access; restrict databases to the application subnet or private endpoints.'),
 'nsg-open-all': ('NS-1', 'network', 'A rule allowing every port from the internet leaves only the host itself as protection.', 'Replace with rules for the specific ports and sources needed.'),
 'nsg-open-other': ('NS-1', 'network', 'Non-web ports open to the internet should each be deliberate.', 'Confirm each is needed from anywhere; restrict to known peers where possible.'),
 'subnet-no-nsg': ('NS-1', 'network', 'A subnet with no network security group has no filtering between it and anything that can route to it.', 'Attach an NSG to every subnet (gateway and firewall subnets excepted).'),
 'no-flow-logs': ('LT-4', 'logging', 'With no flow logs there is no record of network traffic to confirm or rule out exposure.', 'Enable virtual network flow logs to a storage account and Traffic Analytics.'),
 'storage-public-blob': ('NS-2', 'data', 'The account allows containers to be made anonymously readable; any container set to public is open to the internet.', 'Set allowBlobPublicAccess to false unless a container is deliberately public.'),
 'storage-public-container': ('NS-2', 'data', 'A container is readable by anyone on the internet without authentication.', 'Set the container access level to private; serve public content through a CDN with controlled origin access.'),
 'storage-http': ('DP-3', 'data', 'The account accepts unencrypted HTTP.', 'Enable "secure transfer required".'),
 'storage-tls': ('DP-3', 'data', 'TLS versions below 1.2 have known weaknesses.', 'Set the minimum TLS version to 1.2.'),
 'storage-open-network': ('NS-2', 'data', 'The storage firewall allows all networks, so the account key or a SAS token is the only control.', 'Set the default network action to Deny and allow specific networks or private endpoints.'),
 'storage-shared-key': ('IM-1', 'data', 'Shared keys are full-control credentials that cannot be attributed to a person or scoped.', 'Disable shared key access and use Entra ID authorization.'),
 'storage-no-soft-delete': ('BR-1', 'continuity', 'Without blob soft delete or versioning a deletion or overwrite is permanent.', 'Enable blob and container soft delete (and versioning for important data).'),
 'kv-no-purge-protection': ('DP-8', 'continuity', 'Without purge protection a deleted vault and its keys can be permanently destroyed, taking with them anything encrypted under those keys.', 'Enable purge protection (irreversible, which is the point).'),
 'kv-access-policies': ('PA-7', 'identity', 'Vault access policies are all-or-nothing per object type and sit outside Azure RBAC reviews.', 'Migrate the vault to the Azure RBAC permission model.'),
 'kv-open-network': ('NS-2', 'data', 'The vault is reachable from any network.', 'Restrict to selected networks or a private endpoint.'),
 'kv-no-logs': ('LT-3', 'logging', 'Without diagnostic logs there is no record of who read which secret.', 'Send AuditEvent logs to the central workspace.'),
 'sql-open-firewall': ('NS-2', 'network', 'The server firewall admits the whole internet; only the login stands between an attacker and the data.', 'Remove the rule; use private endpoints or specific source ranges.'),
 'sql-allow-azure': ('NS-2', 'network', 'The "Allow Azure services" rule admits traffic from every Azure customer, not just this tenant.', 'Remove it and use private endpoints or virtual network rules.'),
 'sql-no-entra-admin': ('IM-1', 'identity', 'Without an Entra admin the server relies on SQL logins, which have no MFA or central lifecycle.', 'Set an Entra ID admin group and move to Entra-only authentication.'),
 'sql-no-audit': ('LT-3', 'logging', 'Without auditing there is no record of database access.', 'Enable server auditing to the central workspace.'),
 'sql-tls': ('DP-3', 'data', 'The server accepts TLS below 1.2.', 'Set minimal TLS version to 1.2.'),
 'sql-not-zone-redundant': ('BR-2', 'continuity', 'A database that is not zone redundant is unavailable during a zone failure until failover or restore.', 'Enable zone redundancy and a failover group for production databases.'),
 'db-open-firewall': ('NS-2', 'network', 'The database server firewall admits the whole internet.', 'Remove the rule; use private access or specific source ranges.'),
 'app-http': ('DP-3', 'data', 'The app serves plain HTTP.', 'Enable HTTPS Only.'),
 'app-weak-config': ('PV-2', 'hygiene', 'Old TLS, FTP deployment or remote debugging widen the app\'s attack surface.', 'Set minimum TLS 1.2, FTPS disabled or FTPS-only, remote debugging off.'),
 'vm-no-backup': ('BR-1', 'continuity', 'A virtual machine with no backup cannot be restored with its data after deletion, corruption or ransomware.', 'Protect it with Azure Backup, or confirm it is stateless and rebuildable from code.'),
 'vm-single-zone': ('BR-2', 'continuity', 'Virtual machines with no availability zone or set share fate with a single host or datacenter.', 'Deploy across zones (or an availability set) behind a load balancer.'),
 'backup-no-immutability': ('BR-2', 'continuity', 'A backup vault without soft delete or immutability can have its recovery points deleted by the same attacker who encrypted production.', 'Enable soft delete and immutability on the vault, with multi-user authorization for changes.'),
 'aks-public-api': ('NS-2', 'network', 'The cluster API server is reachable from the internet with no address restriction.', 'Use a private cluster or authorized IP ranges.'),
 'redis-weak': ('DP-3', 'data', 'The cache accepts unencrypted connections or old TLS.', 'Disable the non-TLS port and set minimum TLS 1.2.'),
 'no-locks': ('AM-4', 'continuity', 'With no resource locks, one mistaken delete removes production resources such as the log workspace or key vaults.', 'Put CanNotDelete locks on the critical few resources.'),
 'no-policy': ('GS-1', 'hygiene', 'With no Azure Policy assignments beyond the default, nothing enforces the settings above on new resources.', 'Assign baseline policies at a management group: required diagnostic settings, allowed locations, deny public network access for data services.'),
 'flat-management-groups': ('GS-2', 'hygiene', 'All subscriptions sit directly under the root, so policy and access cannot be applied differently to production and non-production.', 'Create management groups (for example platform, production, non-production, sandbox) and move subscriptions under them.'),
}
ADMIN = {22: 'SSH', 3389: 'RDP', 23: 'Telnet', 21: 'FTP', 445: 'SMB', 5900: 'VNC', 5985: 'WinRM', 5986: 'WinRM', 2375: 'Docker', 6443: 'Kubernetes API'}
DATA = {1433: 'SQL Server', 3306: 'MySQL', 5432: 'PostgreSQL', 1521: 'Oracle', 27017: 'MongoDB', 6379: 'Redis', 9200: 'Elasticsearch', 11211: 'Memcached', 5601: 'Kibana', 9092: 'Kafka'}
INTERNET = {'*', '0.0.0.0/0', 'internet', 'any', '::/0'}
PRIV_ROLES = ('Owner', 'User Access Administrator', 'Role Based Access Control Administrator')


def rows(d):
    if isinstance(d, dict):
        return d['value'] if isinstance(d.get('value'), list) else []
    return d if isinstance(d, list) else []


def g(d, path, default=None):
    """Nested get that tolerates the 'properties' wrapper some az commands keep and others flatten."""
    for root in (d, (d or {}).get('properties') if isinstance(d, dict) else None):
        cur = root
        for k in path.split('.'):
            cur = cur.get(k) if isinstance(cur, dict) else None
        if cur is not None:
            return cur
    return default


def low(s):
    return (s or '').lower()


def entra_checks(F, T):
    E = T / 'entra'
    sd, ca = load(E / 'security-defaults.json'), load(E / 'ca-policies.json')
    have_sd, have_ca = isinstance(sd, dict) and 'isEnabled' in sd, isinstance(ca, dict) and 'value' in ca
    defaults_on = bool(sd.get('isEnabled')) if have_sd else False
    enabled = [p for p in rows(ca) if p.get('state') == 'enabled']

    def all_users(p):
        return 'All' in (g(p, 'conditions.users.includeUsers') or [])

    def all_apps(p):
        return 'All' in (g(p, 'conditions.applications.includeApplications') or [])

    def requires_mfa(p):
        return 'mfa' in (g(p, 'grantControls.builtInControls') or []) or bool(g(p, 'grantControls.authenticationStrength'))
    mfa_enforced = defaults_on or any(all_users(p) and all_apps(p) and requires_mfa(p) for p in enabled)
    if have_sd and (have_ca or defaults_on):
        if not mfa_enforced:
            F.add('no-mfa-policy', 'critical', 'No tenant-wide MFA requirement: Security Defaults are off and no Conditional Access policy requires MFA for all users', 'tenant',
                  f"Security Defaults: off. Enabled Conditional Access policies: {len(enabled)} ({', '.join(p.get('displayName', '?') for p in enabled) or 'none'}); none targets All users with an MFA grant.", E / 'ca-policies.json')
        legacy = defaults_on or any(('exchangeActiveSync' in (g(p, 'conditions.clientAppTypes') or []) or 'other' in (g(p, 'conditions.clientAppTypes') or []))
                                    and 'block' in (g(p, 'grantControls.builtInControls') or []) for p in enabled)
        if not legacy:
            F.add('legacy-auth', 'high', 'Legacy authentication is not blocked', 'tenant', 'No enabled Conditional Access policy blocks the legacy client app types, and Security Defaults are off.', E / 'ca-policies.json')

    reg = rows(load(E / 'mfa-registration.json'))
    if reg:
        members = [u for u in reg if low(u.get('userType')) != 'guest']
        adm = [u.get('userPrincipalName') for u in members if u.get('isAdmin') and not u.get('isMfaRegistered')]
        if adm:
            F.add('admin-no-mfa', 'critical', f'{len(adm)} administrator account(s) have no MFA method registered', 'entra-admins', ', '.join(adm), E / 'mfa-registration.json',
                  extra={"note": "Break-glass accounts are often deliberately excluded; confirm which these are."})
        rest = [u.get('userPrincipalName') for u in members if not u.get('isAdmin') and not u.get('isMfaRegistered')]
        if rest:
            F.add('users-no-mfa', 'medium' if mfa_enforced else 'high', f'{len(rest)} of {len(members)} member accounts have no MFA method registered', 'entra-users',
                  ', '.join(rest[:40]) + (' ...' if len(rest) > 40 else ''), E / 'mfa-registration.json')
    for role in rows(load(E / 'directory-roles.json')):
        mem = role.get('members') or []
        users = [m for m in mem if 'user' in low(m.get('@odata.type'))]
        if role.get('displayName') == 'Global Administrator':
            if len(users) > 5 or len(users) < 2:
                F.add('global-admins', 'medium', f'{len(users)} Global Administrators (target: 2 to 4 plus break-glass)', 'global-administrator',
                      ', '.join(m.get('userPrincipalName') or m.get('displayName', '?') for m in users), E / 'directory-roles.json')
        guests = [m.get('userPrincipalName') for m in users if '#EXT#' in (m.get('userPrincipalName') or '')]
        if guests and 'Administrator' in (role.get('displayName') or ''):
            F.add('guest-privileged', 'high', f'Guest account(s) hold the {role["displayName"]} role', role['displayName'], ', '.join(guests), E / 'directory-roles.json')
    ap = load(E / 'authorization-policy.json')
    ap = rows(ap)[0] if rows(ap) else ap
    if isinstance(ap, dict) and ap:
        grants = g(ap, 'defaultUserRolePermissions.permissionGrantPoliciesAssigned') or []
        if any('microsoft-user-default-legacy' in x for x in grants):
            F.add('user-consent', 'medium', 'Users can consent to any application requesting access to company data', 'tenant', f"permissionGrantPoliciesAssigned: {grants}", E / 'authorization-policy.json')
        if ap.get('allowInvitesFrom') == 'everyone':
            F.add('guest-invite', 'low', 'Anyone in the directory, including guests, can invite guests', 'tenant', 'allowInvitesFrom = everyone', E / 'authorization-policy.json')
    never, expired = [], []
    for app in rows(load(E / 'applications.json')):
        for c in app.get('passwordCredentials') or []:
            left = days_since(c.get('endDateTime'))
            if left is None:
                continue
            if left > 0:
                expired.append(app.get('displayName'))
            elif -left > 730:
                never.append(f"{app.get('displayName')} ({-left // 365}y left)")
    if never or expired:
        F.add('app-secrets', 'medium', f'{len(never)} app registration secret(s) valid for more than two years; {len(set(expired))} app(s) carry expired secrets', 'app-registrations',
              'Long-lived: ' + (', '.join(never[:25]) or 'none') + '. Expired: ' + (', '.join(sorted(set(expired))[:25]) or 'none'), E / 'applications.json')


def nsg_exposure(rule):
    """Return (kind, label) for an inbound allow-from-internet rule, else None."""
    if low(g(rule, 'direction')) != 'inbound' or low(g(rule, 'access')) != 'allow':
        return None
    srcs = {low(g(rule, 'sourceAddressPrefix'))} | {low(x) for x in g(rule, 'sourceAddressPrefixes') or []}
    if not (srcs & INTERNET):
        return None
    ports = [g(rule, 'destinationPortRange')] + list(g(rule, 'destinationPortRanges') or [])
    proto = low(g(rule, 'protocol'))
    kinds, labels = set(), []
    for p in filter(None, ports):
        if p == '*':
            return 'all', 'all ports'
        lo, _, hi = str(p).partition('-')
        try:
            lo, hi = int(lo), int(hi or lo)
        except ValueError:
            continue
        if lo == 0 and hi >= 65535:
            return 'all', 'all ports'
        hit = [f"{n} ({q})" for q, n in {**ADMIN, **DATA}.items() if lo <= q <= hi] if proto in ('tcp', '*') else []
        if any(lo <= q <= hi for q in ADMIN) and proto in ('tcp', '*'):
            kinds.add('admin'); labels += hit
        elif hit:
            kinds.add('data'); labels += hit
        elif lo == hi and lo in (80, 443):
            kinds.add('web')
        else:
            kinds.add('other'); labels.append(f"{proto}/{p}")
    for k in ('admin', 'data', 'other'):
        if k in kinds:
            return ('admin' if k in ('admin', 'data') else 'other'), ', '.join(labels)
    return None


def subscription_checks(F, R, sub, name):
    raw, det = R / 'raw' / sub, R / 'detail' / sub
    L = lambda f: rows(load(raw / f"{f}.json"))
    A = lambda check, sev, title, res, detail, file: F.add(check, sev, f"[{name}] {title}", res, detail, file, region=name, extra={"subscription_id": sub})

    ra_inherited = det / 'role-assignments-inherited.json'
    ra_file = ra_inherited if has_data(ra_inherited) and rows(load(ra_inherited)) else raw / 'role-assignments.json'
    ras = rows(load(ra_file))
    sub_scope = [a for a in ras if low(a.get('scope')).rstrip('/') in (f"/subscriptions/{low(sub)}", '/') or '/managementgroups/' in low(a.get('scope'))]
    owners = [a for a in sub_scope if a.get('roleDefinitionName') == 'Owner']
    if len(owners) > 3:
        A('too-many-owners', 'medium', f'{len(owners)} Owner assignments apply at subscription scope', 'owners',
          ', '.join(f"{a.get('principalName') or a.get('principalId')} ({a.get('principalType')})" for a in owners), ra_file)
    ext = [a for a in sub_scope if a.get('roleDefinitionName') in PRIV_ROLES and '#EXT#' in (a.get('principalName') or '')]
    if ext:
        A('external-owner', 'high', f'{len(ext)} guest identit(ies) hold Owner-level roles on the subscription', 'guest-owners', ', '.join(f"{a['principalName']} ({a['roleDefinitionName']})" for a in ext), ra_file)
    sps = [a for a in sub_scope if a.get('principalType') == 'ServicePrincipal' and a.get('roleDefinitionName') in PRIV_ROLES + ('Contributor',)]
    if sps:
        A('sp-privileged', 'medium', f'{len(sps)} service principal(s) hold Owner or Contributor at subscription scope or above', 'service-principals',
          ', '.join(f"{a.get('principalName') or a.get('principalId')} ({a['roleDefinitionName']})" for a in sps), ra_file)
    for rd in L('role-definitions-custom'):
        acts = [x for p in (g(rd, 'permissions') or []) for x in (p.get('actions') or [])]
        if '*' in acts:
            A('custom-owner-role', 'medium', f'Custom role "{g(rd, "roleName")}" allows every action', g(rd, 'roleName'), 'actions: *', raw / 'role-definitions-custom.json')

    diag = L('diag-subscription')
    if has_data(raw / 'diag-subscription.json') and not diag:
        A('no-activity-log-export', 'high', 'The Activity Log is not exported anywhere', 'activity-log', 'No subscription diagnostic setting; history is limited to 90 days.', raw / 'diag-subscription.json')
    free = [p.get('name') for p in L('defender-pricing') if low(g(p, 'pricingTier')) == 'free' and not g(p, 'deprecated')]
    if free:
        A('defender-off', 'medium', f'Microsoft Defender plans are off for {len(free)} resource type(s)', 'defender-plans', ', '.join(sorted(free)), raw / 'defender-pricing.json')
    if has_data(raw / 'defender-contacts.json') and not L('defender-contacts'):
        A('no-security-contact', 'low', 'No security contact is set for Defender alerts', 'defender-contact', 'security contact list is empty', raw / 'defender-contacts.json')
    sev_of = {m.get('name'): low(g(m, 'severity')) for m in L('defender-assessment-metadata')}
    grouped = {}
    for a in L('defender-assessments'):
        if low(g(a, 'status.code')) == 'unhealthy':
            grouped.setdefault((a.get('name'), g(a, 'displayName')), []).append((g(a, 'resourceDetails.id') or g(a, 'resourceDetails.Id') or a.get('id', '')).split('/providers/Microsoft.Security')[0])
    for (key, title), res in grouped.items():
        sev = {'high': 'high', 'medium': 'medium', 'low': 'low'}.get(sev_of.get(key), 'low')
        F.add('defender-assessment', sev, f"[{name}] Defender: {title} ({len(res)} resource(s))", f"defender-{key}", ', '.join(x.split('/')[-1] for x in res[:25]),
              raw / 'defender-assessments.json', region=name, extra={"source": "defender", "defender_assessment": key, "subscription_id": sub})

    # network
    nics = L('nics')
    nic_public = {low(n['id']) for n in nics if any(g(c, 'publicIPAddress') or g(c, 'publicIpAddress') for c in n.get('ipConfigurations') or [])}
    subnet_public = {low(g(c, 'subnet.id')) for n in nics if low(n['id']) in nic_public for c in n.get('ipConfigurations') or []}
    for nsg in L('nsgs'):
        att_n = [low(x.get('id')) for x in g(nsg, 'networkInterfaces') or []]
        att_s = [low(x.get('id')) for x in g(nsg, 'subnets') or []]
        attached = bool(att_n or att_s)
        public = bool(set(att_n) & nic_public or set(att_s) & subnet_public)
        ctx = f"attached to {len(att_n)} NIC(s) and {len(att_s)} subnet(s); " + ('at least one member has a public IP' if public else 'no member has a public IP directly (a load balancer or gateway may still front it)')
        hits = {}
        for r in g(nsg, 'securityRules') or []:
            e = nsg_exposure(r)
            if e:
                hits.setdefault(e[0], []).append(f"{g(r, 'name')}: {e[1]}")
        sev = 'critical' if public else ('medium' if attached else 'low')
        if 'all' in hits:
            A('nsg-open-all', sev, f'NSG {nsg["name"]} allows the internet on all ports', nsg['name'], '; '.join(hits['all']) + '. ' + ctx, raw / 'nsgs.json')
        if 'admin' in hits:
            A('nsg-open-admin', sev, f'NSG {nsg["name"]} allows the internet to reach {", ".join(h.split(": ", 1)[1] for h in hits["admin"])}', nsg['name'], '; '.join(hits['admin']) + '. ' + ctx, raw / 'nsgs.json')
        if 'other' in hits and attached:
            A('nsg-open-other', 'medium' if public else 'low', f'NSG {nsg["name"]} allows the internet on non-web ports', nsg['name'], '; '.join(hits['other']) + '. ' + ctx, raw / 'nsgs.json')
    bare = []
    for v in L('vnets'):
        for s in g(v, 'subnets') or []:
            if not g(s, 'networkSecurityGroup') and s.get('name') not in ('GatewaySubnet', 'AzureFirewallSubnet', 'AzureFirewallManagementSubnet', 'AzureBastionSubnet', 'RouteServerSubnet'):
                bare.append(f"{v['name']}/{s['name']}")
    if bare:
        A('subnet-no-nsg', 'medium', f'{len(bare)} subnet(s) have no network security group', 'subnets', ', '.join(bare), raw / 'vnets.json')
    if L('vnets') and (has_data(raw / 'network-watchers.json') or list((det / 'network').glob('flow-logs-*.json'))) and not any(rows(load(f)) for f in (det / 'network').glob('flow-logs-*.json')):
        A('no-flow-logs', 'low', 'No network flow logs are configured', 'flow-logs', 'flow-log list is empty for every Network Watcher location', det / 'network')

    # storage
    open_net, shared, nosoft = [], [], []
    for sa in L('storage-accounts'):
        n, f = sa['name'], raw / 'storage-accounts.json'
        pub_containers = [c.get('name') for c in rows(load(det / 'storage' / f"containers-{n}.json")) if low(g(c, 'publicAccess')) not in ('', 'none')]
        if pub_containers:
            A('storage-public-container', 'critical', f'Storage account {n} has {len(pub_containers)} anonymously readable container(s)', n, ', '.join(pub_containers), det / 'storage' / f"containers-{n}.json")
        elif g(sa, 'allowBlobPublicAccess'):
            A('storage-public-blob', 'medium', f'Storage account {n} permits anonymous blob access', n, 'allowBlobPublicAccess = true (no public container found, or containers not listed)', f)
        if g(sa, 'enableHttpsTrafficOnly') is False:
            A('storage-http', 'high', f'Storage account {n} accepts unencrypted HTTP', n, 'enableHttpsTrafficOnly = false', f)
        if low(g(sa, 'minimumTlsVersion')) in ('tls1_0', 'tls1_1'):
            A('storage-tls', 'medium', f'Storage account {n} allows {g(sa, "minimumTlsVersion")}', n, f"minimumTlsVersion = {g(sa, 'minimumTlsVersion')}", f)
        if low(g(sa, 'networkRuleSet.defaultAction') or g(sa, 'networkAcls.defaultAction')) == 'allow' and low(g(sa, 'publicNetworkAccess')) != 'disabled':
            open_net.append(n)
        if g(sa, 'allowSharedKeyAccess') is not False:
            shared.append(n)
        bs = load(det / 'storage' / f"blob-{n}.json")
        if isinstance(bs, dict) and bs and not g(bs, 'deleteRetentionPolicy.enabled') and not g(bs, 'isVersioningEnabled'):
            nosoft.append(n)
    if open_net:
        A('storage-open-network', 'low', f'{len(open_net)} storage account(s) accept connections from any network', 'storage-accounts', ', '.join(open_net), raw / 'storage-accounts.json')
    if shared:
        A('storage-shared-key', 'low', f'{len(shared)} storage account(s) allow shared key access', 'storage-accounts', ', '.join(shared), raw / 'storage-accounts.json')
    if nosoft:
        A('storage-no-soft-delete', 'medium', f'{len(nosoft)} storage account(s) have neither blob soft delete nor versioning', 'storage-accounts', ', '.join(nosoft), det / 'storage')

    for f in sorted((det / 'keyvault').glob('*.json')):
        if f.name.startswith('diag-'):
            continue
        kv = load(f)
        if not isinstance(kv, dict) or not kv:
            continue
        n = kv.get('name', f.stem)
        if not g(kv, 'enablePurgeProtection'):
            A('kv-no-purge-protection', 'medium', f'Key vault {n} has purge protection off', n, 'enablePurgeProtection is not true', f)
        if not g(kv, 'enableRbacAuthorization'):
            A('kv-access-policies', 'low', f'Key vault {n} uses access policies rather than Azure RBAC', n, f"{len(g(kv, 'accessPolicies') or [])} access policies", f)
        if low(g(kv, 'publicNetworkAccess')) != 'disabled' and low(g(kv, 'networkAcls.defaultAction') or 'allow') == 'allow':
            A('kv-open-network', 'low', f'Key vault {n} is reachable from any network', n, 'no network restriction', f)
        if has_data(det / 'keyvault' / f"diag-{n}.json") and not rows(load(det / 'keyvault' / f"diag-{n}.json")):
            A('kv-no-logs', 'medium', f'Key vault {n} has no diagnostic logging', n, 'no diagnostic settings', det / 'keyvault' / f"diag-{n}.json")

    for s in L('sql-servers'):
        n = s['name']
        for r in rows(load(det / 'sql' / f"firewall-{n}.json")):
            a, b = g(r, 'startIpAddress'), g(r, 'endIpAddress')
            if a == '0.0.0.0' and b == '255.255.255.255':
                A('sql-open-firewall', 'critical', f'SQL server {n} firewall allows the entire internet', n, f"rule {r.get('name')}: {a} - {b}", det / 'sql' / f"firewall-{n}.json")
            elif a == '0.0.0.0' and b == '0.0.0.0':
                A('sql-allow-azure', 'medium', f'SQL server {n} allows all Azure services', n, f"rule {r.get('name')}", det / 'sql' / f"firewall-{n}.json")
        if has_data(det / 'sql' / f"ad-admin-{n}.json") and not rows(load(det / 'sql' / f"ad-admin-{n}.json")) and not g(s, 'administrators.login'):
            A('sql-no-entra-admin', 'medium', f'SQL server {n} has no Entra ID administrator', n, 'ad-admin list is empty', det / 'sql' / f"ad-admin-{n}.json")
        aud = load(det / 'sql' / f"audit-{n}.json")
        if isinstance(aud, dict) and aud and low(g(aud, 'state')) != 'enabled':
            A('sql-no-audit', 'medium', f'SQL server {n} auditing is off', n, f"state = {g(aud, 'state')}", det / 'sql' / f"audit-{n}.json")
        if str(g(s, 'minimalTlsVersion') or '1.2') in ('1.0', '1.1', 'None'):
            A('sql-tls', 'medium', f'SQL server {n} accepts TLS below 1.2', n, f"minimalTlsVersion = {g(s, 'minimalTlsVersion')}", raw / 'sql-servers.json')
        nz = [d['name'] for d in rows(load(det / 'sql' / f"databases-{n}.json")) if d.get('name') != 'master' and not g(d, 'zoneRedundant')]
        if nz:
            A('sql-not-zone-redundant', 'low', f'SQL server {n}: {len(nz)} database(s) are not zone redundant', n, ', '.join(nz), det / 'sql' / f"databases-{n}.json")
    for kind in ('postgres', 'mysql'):
        for f in sorted((det / kind).glob('firewall-*.json')):
            for r in rows(load(f)):
                if g(r, 'startIpAddress') == '0.0.0.0' and g(r, 'endIpAddress') == '255.255.255.255':
                    A('db-open-firewall', 'critical', f'{kind} server {f.stem[9:]} firewall allows the entire internet', f.stem[9:], f"rule {r.get('name')}", f)

    for kind, file in (('webapp', 'webapps'), ('functionapp', 'functionapps')):
        for a in L(file):
            n = a['name']
            if g(a, 'httpsOnly') is False:
                A('app-http', 'medium', f'App {n} does not enforce HTTPS', n, 'httpsOnly = false', raw / f"{file}.json")
            cfg = load(det / kind / f"config-{n}.json")
            cfg = cfg[0] if isinstance(cfg, list) and cfg else cfg
            if isinstance(cfg, dict) and cfg:
                weak = [x for x, bad in ((f"min TLS {g(cfg, 'minTlsVersion')}", str(g(cfg, 'minTlsVersion') or '1.2') in ('1.0', '1.1')),
                                         ('FTP allowed', low(g(cfg, 'ftpsState')) == 'allallowed'), ('remote debugging on', bool(g(cfg, 'remoteDebuggingEnabled')))) if bad]
                if weak:
                    A('app-weak-config', 'low', f'App {n}: ' + ', '.join(weak), n, ', '.join(weak), det / kind / f"config-{n}.json")

    protected = set()
    for f in sorted((det / 'backup').glob('items-*.json')):
        for it in rows(load(f)):
            protected.add(low(g(it, 'sourceResourceId') or g(it, 'virtualMachineId') or ''))
    vms = L('vms')
    nobackup = [v['name'] for v in vms if low(v.get('id')) not in protected]
    if nobackup:
        A('vm-no-backup', 'medium', f'{len(nobackup)} of {len(vms)} virtual machine(s) are not protected by Azure Backup', 'vm-backups', ', '.join(nobackup), det / 'backup')
    single = [v['name'] for v in vms if not v.get('zones') and not g(v, 'availabilitySet') and not g(v, 'virtualMachineScaleSet')]
    if single:
        A('vm-single-zone', 'low', f'{len(single)} of {len(vms)} virtual machine(s) have no zone or availability set', 'vm-zones', ', '.join(single), raw / 'vms.json')
    for f in sorted((det / 'backup').glob('properties-*.json')):
        bp = load(f)
        bp = bp[0] if isinstance(bp, list) and bp else bp
        if isinstance(bp, dict) and bp and low(g(bp, 'softDeleteFeatureState')) not in ('enabled', 'alwayson'):
            A('backup-no-immutability', 'medium', f'Backup vault {f.stem[11:]} has soft delete off', f.stem[11:], f"softDeleteFeatureState = {g(bp, 'softDeleteFeatureState')}", f)
    for c in L('aks'):
        prof = g(c, 'apiServerAccessProfile') or {}
        if not prof.get('enablePrivateCluster') and not prof.get('authorizedIpRanges'):
            A('aks-public-api', 'medium', f'AKS cluster {c["name"]} API server is open to the internet', c['name'], 'not private and no authorized IP ranges', raw / 'aks.json')
    for c in L('redis'):
        weak = [x for x, bad in (('non-TLS port enabled', bool(g(c, 'enableNonSslPort'))), (f"min TLS {g(c, 'minimumTlsVersion')}", str(g(c, 'minimumTlsVersion') or '1.2') in ('1.0', '1.1'))) if bad]
        if weak:
            A('redis-weak', 'medium', f'Redis cache {c["name"]}: ' + ', '.join(weak), c['name'], ', '.join(weak), raw / 'redis.json')
    if L('resources') and has_data(raw / 'locks.json') and not L('locks'):
        A('no-locks', 'low', 'No resource locks exist', 'locks', 'lock list is empty', raw / 'locks.json')
    custom = [p for p in L('policy-assignments') if 'securitycenterbuiltin' not in low(p.get('name')) and 'asc default' not in low(g(p, 'displayName'))]
    if L('resources') and has_data(raw / 'policy-assignments.json') and not custom:
        A('no-policy', 'medium', 'No Azure Policy assignments beyond the Defender default', 'policy', f"{len(L('policy-assignments'))} assignment(s) in total", raw / 'policy-assignments.json')


def main():
    R = Path(sys.argv[1]).expanduser()
    meta = json.loads((R / 'collect-log.json').read_text(encoding='utf-8'))
    F = Findings('azure', meta['account'], C)
    T = R / 'raw' / 'tenant'
    entra_checks(F, T)
    mgs = rows(load(T / 'management-groups.json'))
    if len(meta['subscriptions']) > 1 and len(mgs) <= 1:
        F.add('flat-management-groups', 'low', f"{len(meta['subscriptions'])} subscriptions sit under the root with no management group structure", 'management-groups',
              f"{len(mgs)} management group(s) visible", T / 'management-groups.json')
    for s in meta['subscriptions']:
        subscription_checks(F, R, s['id'], s['name'])
    F.write(R / 'findings.json')


if __name__ == '__main__':
    main()

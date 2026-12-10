#!/usr/bin/env python3
"""Read-only Azure evidence collector for the cloud-audit skill.

usage: collect_azure.py --out ~/cloud-audit/azure/<tenant>/<date> [--subscriptions id1,id2] [--skip-entra]

Needs an `az login` session whose identity holds Reader and Security Reader at
the tenant root management group (so every subscription is visible), plus
Global Reader in Entra ID for the identity section. Reader cannot list keys,
app settings or secrets, which is the main protection; guard() is the second.

Layout: raw/tenant/*.json (subscriptions, management groups, Entra ID),
raw/<subscription-id>/*.json, detail/<subscription-id>/..., collect-log.json.
Entra calls go to Microsoft Graph through `az rest --method get`.
"""
import argparse, json, re, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from scrub import scrub  # noqa: E402

VERBS = {'list', 'show', 'summarize'}
DENY = {'keys', 'key', 'secret', 'secrets', 'credential', 'credentials', 'appsettings', 'connection', 'publishing',
        'sas', 'token', 'password', 'download', 'export', 'invoke', 'run', 'command', 'ssh', 'exec', 'logs'}
ALLOWED_REST_PREFIXES = ('https://graph.microsoft.com/', 'https://management.azure.com/')
LOG = []
GRAPH = 'https://graph.microsoft.com/v1.0'
ENTRA = {
    'organization': '/organization',
    'domains': '/domains',
    'security-defaults': '/policies/identitySecurityDefaultsEnforcementPolicy',
    'authorization-policy': '/policies/authorizationPolicy',
    'ca-policies': '/identity/conditionalAccess/policies',
    'ca-named-locations': '/identity/conditionalAccess/namedLocations',
    'directory-roles': '/directoryRoles?$expand=members',
    'role-eligibility': '/roleManagement/directory/roleEligibilityScheduleInstances',
    'mfa-registration': '/reports/authenticationMethods/userRegistrationDetails',
    'applications': '/applications?$select=id,appId,displayName,signInAudience,passwordCredentials,keyCredentials&$top=999',
    'guests': "/users?$filter=userType eq 'Guest'&$select=id,userPrincipalName,accountEnabled,createdDateTime&$top=999",
}


def guard(args):
    positional = []
    for a in args:
        if str(a).startswith('-'):
            break
        positional.append(str(a))
    words = set(re.split(r'[\s\-]+', ' '.join(positional)))
    if positional[:1] == ['rest']:
        methods, urls = [], []
        i = 1
        while i < len(args):
            tok = str(args[i])
            if tok in ('--method', '-m'):
                if i + 1 >= len(args):
                    return False
                methods.append(str(args[i + 1]).lower())
                i += 2
            elif tok.startswith('--method=') or tok.startswith('-m='):
                methods.append(tok.split('=', 1)[1].lower())
                i += 1
            elif tok in ('--url', '-u', '--uri'):
                if i + 1 >= len(args):
                    return False
                urls.append(str(args[i + 1]))
                i += 2
            elif tok.startswith(('--url=', '-u=', '--uri=')):
                urls.append(tok.split('=', 1)[1])
                i += 1
            else:
                i += 1
        return bool(methods) and all(m == 'get' for m in methods) and bool(urls) and all(u.startswith(ALLOWED_REST_PREFIXES) for u in urls)
    return bool(positional) and positional[-1] in VERBS and not (words & DENY)


def az(args, sub=None, timeout=300):
    if not guard(args):
        return {"_blocked": "refused: not a read-only metadata call"}
    exe = shutil.which('az') or 'az'
    cmd = [exe] + [str(a) for a in args] + ['-o', 'json', '--only-show-errors']
    if sub:
        cmd += ['--subscription', sub]
    try:
        p = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"_error": "timeout"}
    if p.returncode != 0:
        return {"_error": p.stderr.strip()[-400:]}
    out = p.stdout.strip()
    if not out:
        return []
    try:
        return json.loads(out)
    except ValueError:
        return {"_error": "non-json output: " + out[:200]}


def save(path, data, call=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(scrub(data), indent=1, default=str), encoding='utf-8')
    if isinstance(data, dict) and ('_error' in data or '_blocked' in data):
        LOG.append({"file": str(path), "call": call, "problem": data.get('_error') or data.get('_blocked')})


def load(path):
    try:
        d = json.loads(Path(path).read_text(encoding='utf-8'))
        return [] if isinstance(d, dict) and ('_error' in d or '_blocked' in d) else d
    except Exception:
        return []


def rows(d):
    if isinstance(d, dict):
        return d.get('value', []) if isinstance(d.get('value'), list) else []
    return d if isinstance(d, list) else []


def graph(path):
    """GET a Graph collection, following paging (bounded)."""
    url, items, first = GRAPH + path, [], None
    for _ in range(30):
        d = az(['rest', '--method', 'get', '--url', url])
        if not isinstance(d, dict) or '_error' in d or '_blocked' in d:
            return d if first is None else {"value": items, "_partial": d.get('_error')}
        if 'value' not in d:
            return d
        first = d
        items += d['value']
        url = d.get('@odata.nextLink')
        if not url:
            break
    return {"value": items}


def manifest(name):
    out = []
    for line in (HERE / 'manifests' / name).read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if line and not line.startswith('#') and '|' in line:
            n, c = line.split('|', 1)
            out.append((n.strip(), c.split()))
    return out


def rg_of(rid):
    m = re.search(r'/resourceGroups/([^/]+)', rid or '', re.I)
    return m.group(1) if m else None


def subscription_detail(pool, sub, raw, d):
    jobs = []
    J = lambda path, args: jobs.append((path, args))
    for kv in rows(load(raw / 'keyvaults.json')):
        J(d / 'keyvault' / f"{kv['name']}.json", ['keyvault', 'show', '--name', kv['name']])
        if kv.get('id'):
            J(d / 'keyvault' / f"diag-{kv['name']}.json", ['monitor', 'diagnostic-settings', 'list', '--resource', kv['id']])
    for s in rows(load(raw / 'sql-servers.json')):
        n, rg = s['name'], s.get('resourceGroup') or rg_of(s.get('id'))
        if not rg:
            continue
        J(d / 'sql' / f"firewall-{n}.json", ['sql', 'server', 'firewall-rule', 'list', '--server', n, '--resource-group', rg])
        J(d / 'sql' / f"audit-{n}.json", ['sql', 'server', 'audit-policy', 'show', '--name', n, '--resource-group', rg])
        J(d / 'sql' / f"ad-admin-{n}.json", ['sql', 'server', 'ad-admin', 'list', '--server', n, '--resource-group', rg])
        J(d / 'sql' / f"databases-{n}.json", ['sql', 'db', 'list', '--server', n, '--resource-group', rg])
    for kind in ('postgres', 'mysql'):
        for s in rows(load(raw / f"{kind}-flex.json")):
            n, rg = s['name'], s.get('resourceGroup') or rg_of(s.get('id'))
            if rg:
                J(d / kind / f"firewall-{n}.json", [kind, 'flexible-server', 'firewall-rule', 'list', '--name', n, '--resource-group', rg])
    for kind, file in (('webapp', 'webapps'), ('functionapp', 'functionapps')):
        for a in rows(load(raw / f"{file}.json")):
            if a.get('id'):
                J(d / kind / f"config-{a['name']}.json", [kind, 'config', 'show', '--ids', a['id']])
    for sa in rows(load(raw / 'storage-accounts.json')):
        n, rg = sa['name'], sa.get('resourceGroup') or rg_of(sa.get('id'))
        if not rg:
            continue
        J(d / 'storage' / f"blob-{n}.json", ['storage', 'account', 'blob-service-properties', 'show', '--account-name', n, '--resource-group', rg])
        J(d / 'storage' / f"containers-{n}.json", ['storage', 'container-rm', 'list', '--storage-account', n, '--resource-group', rg])
    for v in rows(load(raw / 'backup-vaults.json')):
        n, rg = v['name'], v.get('resourceGroup') or rg_of(v.get('id'))
        if not rg:
            continue
        J(d / 'backup' / f"items-{n}.json", ['backup', 'item', 'list', '--vault-name', n, '--resource-group', rg])
        J(d / 'backup' / f"properties-{n}.json", ['backup', 'vault', 'backup-properties', 'show', '--name', n, '--resource-group', rg])
    for z in rows(load(raw / 'dns-zones.json')):
        n, rg = z['name'], z.get('resourceGroup') or rg_of(z.get('id'))
        if rg:
            J(d / 'dns' / f"records-{n}.json", ['network', 'dns', 'record-set', 'list', '--zone-name', n, '--resource-group', rg])
    for w in rows(load(raw / 'network-watchers.json')):
        loc = w.get('location')
        if loc:
            J(d / 'network' / f"flow-logs-{loc}.json", ['network', 'watcher', 'flow-log', 'list', '--location', loc])
    generic = ('microsoft.network/virtualnetworkgateways', 'microsoft.network/connections', 'microsoft.network/azurefirewalls',
               'microsoft.network/bastionhosts', 'microsoft.network/natgateways', 'microsoft.network/frontdoors',
               'microsoft.network/expressroutecircuits', 'microsoft.network/localnetworkgateways')
    for res in rows(load(raw / 'resources.json')):
        if (res.get('type') or '').lower() in generic:
            J(d / 'network' / f"{res['type'].split('/')[-1]}-{res['name']}.json", ['resource', 'show', '--ids', res['id']])
    J(d / 'role-assignments-inherited.json', ['role', 'assignment', 'list', '--scope', f"/subscriptions/{sub}", '--include-inherited'])
    list(pool.map(lambda j: save(j[0], az(j[1], sub), 'az ' + ' '.join(j[1])), jobs))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--subscriptions', help='comma list of subscription ids; default is every enabled subscription')
    ap.add_argument('--skip-entra', action='store_true')
    ap.add_argument('--skip-detail', action='store_true')
    a = ap.parse_args()
    who = az(['account', 'show'])
    if not isinstance(who, dict) or '_error' in who:
        sys.exit("not signed in to Azure. Ask the user to run:  az login   (then re-run). " + str(who)[:200])
    out = Path(a.out).expanduser()
    T, started = out / 'raw' / 'tenant', time.strftime('%Y-%m-%dT%H:%M:%S%z')
    print(f"tenant {who.get('tenantId')} as {(who.get('user') or {}).get('name')} ({(who.get('user') or {}).get('type')})", flush=True)
    save(T / 'whoami.json', who)
    with ThreadPoolExecutor(6) as pool:
        subs_all = az(['account', 'list', '--all'])
        save(T / 'subscriptions.json', subs_all, 'az account list --all')
        save(T / 'management-groups.json', az(['account', 'management-group', 'list']), 'az account management-group list')
        save(T / 'role-assignments-root.json', az(['role', 'assignment', 'list', '--scope', '/', '--include-inherited']), 'az role assignment list --scope /')
        if not a.skip_entra:
            list(pool.map(lambda kv: save(T / 'entra' / f"{kv[0]}.json", graph(kv[1]), 'graph GET ' + kv[1].split('?')[0]), ENTRA.items()))
        want = set((a.subscriptions or '').split(',')) - {''}
        subs = [s for s in rows(subs_all) if s.get('state') == 'Enabled' and s.get('tenantId') == who.get('tenantId') and (not want or s['id'] in want)]
        print(f"subscriptions: {len(subs)} enabled in this tenant: {', '.join(s['name'] for s in subs)}", flush=True)
        for s in subs:
            raw = out / 'raw' / s['id']
            list(pool.map(lambda row: save(raw / f"{row[0]}.json", az(row[1], s['id']), 'az ' + ' '.join(row[1]) + f" [{s['name']}]"), manifest('azure-subscription.txt')))
            if not a.skip_detail:
                subscription_detail(pool, s['id'], raw, out / 'detail' / s['id'])
    meta = {"provider": "azure", "account": who.get('tenantId'), "identity": (who.get('user') or {}).get('name'),
            "started": started, "finished": time.strftime('%Y-%m-%dT%H:%M:%S%z'),
            "subscriptions": [{"id": s['id'], "name": s['name']} for s in subs], "problems": LOG}
    (out / 'collect-log.json').write_text(json.dumps(meta, indent=1), encoding='utf-8')
    print(f"done: {sum(1 for _ in out.rglob('*.json'))} files in {out}; {len(LOG)} calls failed or were denied (see collect-log.json)")


if __name__ == '__main__':
    main()

#!/usr/bin/env python3
"""Build the public footprint: everything an outsider can find or reach.

usage: footprint.py <run-dir> [<run-dir> ...] [--out footprint.json] [--probe]

Give it every run directory of the audit at once (all AWS accounts and the
Azure tenant). DNS in one account routinely points at resources in another, so
ownership can only be resolved across the whole set.

It writes, per run directory, footprint.json and footprint-findings.json, and
with --out a combined footprint for the estate. The footprint has:

  addresses     every public IP, what holds it, and the ports the firewall
                rules open to the internet on it
  hostnames     provider-assigned public names (load balancers, CDNs, API
                gateways, app services, public database endpoints, buckets)
  dns           every public DNS record, with its target classified as
                ours / third-party / unresolved cloud target
  domains       registered domains, expiry, auto-renew, plus email-spoofing
                posture (SPF, DMARC) for each public zone
  third_parties external services our names point at
  unresolved    names pointing at cloud resources we could not find in any
                audited account: subdomain-takeover candidates

This is the inside-out footprint: what configuration says is public. It does
not prove what answers. --probe adds an outside-in check from this machine
(resolve each name, TCP-connect to each port the rules open, read the TLS
certificate). --probe sends traffic to production systems, so only use it when
the user has said to; it touches only addresses and names found in evidence.
"""
import argparse, json, re, socket, ssl, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import Findings, load, days_since  # noqa: E402

C = {
 'dns-dangling': ('Subdomain takeover', 'network', 'A DNS name of ours points at a cloud resource that is not in any audited account. If that resource was deleted, anyone can create one with the same name and serve content, collect cookies and receive mail as us.', 'Find the resource (another account or vendor) or delete the record. Remove DNS records in the same change that removes a resource.'),
 'dns-dead-address': ('DNS hygiene', 'network', 'A DNS record points at an address none of the audited accounts hold. If it was a released cloud address, whoever is assigned it next receives our traffic.', 'Confirm who holds the address; delete the record if nobody does.'),
 'email-spoofing': ('Email authentication', 'identity', 'Without SPF and an enforcing DMARC policy anyone can send mail that appears to come from this domain. That is the cheapest route to phishing staff and customers.', 'Publish SPF, sign with DKIM, and move DMARC to quarantine then reject. Parked domains get "v=spf1 -all" and DMARC reject.'),
 'domain-expiry': ('Domain registration', 'continuity', 'An expired domain takes every service and mailbox on it offline, and can be registered by someone else.', 'Turn on auto-renew and registrar lock; keep registrar contact details current.'),
 'eip-unassociated': ('EC2.12', 'hygiene', 'An unattached public address costs money and, if a DNS record or allow-list still names it, is a stale pointer.', 'Release it after checking no DNS record or partner allow-list references it.'),
 'k8s-api-public': ('EKS.1', 'network', 'The Kubernetes API server is reachable from the whole internet; only authentication protects cluster control.', 'Restrict public access to known ranges or use private endpoint access.'),
 'public-data-endpoint': ('Public data endpoint', 'network', 'A database, cache, search or message service has a public network endpoint. Credentials are then the only control, and the service is exposed to internet-wide scanning and exploitation of the engine itself.', 'Disable public network access and reach it over private networking.'),
 'wildcard-dns': ('DNS hygiene', 'network', 'A wildcard record makes every possible subdomain resolve, which hides typos, widens cookie scope and makes takeover of the target affect unlimited names.', 'Replace with explicit records unless the application needs it.'),
}

# suffix -> (provider label, takeover-prone when the resource is gone)
CLOUD = {
 '.elb.amazonaws.com': ('AWS load balancer', False), '.cloudfront.net': ('AWS CloudFront', True),
 '.s3-website': ('AWS S3 website', True), '.s3.amazonaws.com': ('AWS S3', True), '.amazonaws.com': ('AWS', False),
 '.elasticbeanstalk.com': ('AWS Elastic Beanstalk', True), '.awsglobalaccelerator.com': ('AWS Global Accelerator', False),
 '.amplifyapp.com': ('AWS Amplify', True), '.awsapprunner.com': ('AWS App Runner', False),
 '.azurewebsites.net': ('Azure App Service', True), '.cloudapp.azure.com': ('Azure public IP', True), '.cloudapp.net': ('Azure cloud service', True),
 '.blob.core.windows.net': ('Azure Storage', True), '.web.core.windows.net': ('Azure static website', True),
 '.trafficmanager.net': ('Azure Traffic Manager', True), '.azureedge.net': ('Azure CDN', True), '.azurefd.net': ('Azure Front Door', True),
 '.azurestaticapps.net': ('Azure Static Web Apps', True), '.azure-api.net': ('Azure API Management', True), '.database.windows.net': ('Azure SQL', False), '.azurecontainerapps.io': ('Azure Container Apps', False),
}


def norm(h):
    h = (h or '').strip().rstrip('.').lower()
    return h[len('dualstack.'):] if h.startswith('dualstack.') else h


def tag(o, k='Name'):
    return next((t['Value'] for t in o.get('Tags') or [] if t['Key'] == k), None)


def rows(d):
    if isinstance(d, dict):
        return d['value'] if isinstance(d.get('value'), list) else []
    return d if isinstance(d, list) else []


def world_ports(sgs, gids):
    out = set()
    for gid in gids:
        for p in sgs.get(gid, {}).get('IpPermissions', []):
            if any(x.get('CidrIp') == '0.0.0.0/0' for x in p.get('IpRanges', [])) or any(x.get('CidrIpv6') == '::/0' for x in p.get('Ipv6Ranges', [])):
                lo, hi, pr = p.get('FromPort'), p.get('ToPort'), p.get('IpProtocol')
                out.add('all' if pr == '-1' else (f"{pr}/{lo}" if lo == hi else f"{pr}/{lo}-{hi}"))
    return sorted(out)


def aws_assets(R, meta):
    acct, G = meta['account'], R / 'raw' / 'global'
    fp = {"addresses": [], "hostnames": [], "records": [], "zones": [], "domains": [], "unassociated": [], "extra_findings": []}
    for r in meta['regions_enabled']:
        raw, det = R / 'raw' / r, R / 'detail' / r
        L = lambda f, k: load(raw / f"{f}.json").get(k, [])
        sgs = {g['GroupId']: g for g in L('ec2-sgs', 'SecurityGroups')}
        names = {i['InstanceId']: tag(i) for res in L('ec2-instances', 'Reservations') for i in res.get('Instances', [])}
        for e in L('ec2-enis', 'NetworkInterfaces'):
            ips = {(e.get('Association') or {}).get('PublicIp')} | {(p.get('Association') or {}).get('PublicIp') for p in e.get('PrivateIpAddresses', [])}
            iid = (e.get('Attachment') or {}).get('InstanceId')
            for ip in filter(None, ips):
                fp['addresses'].append({"address": ip, "account": acct, "region": r, "held_by": names.get(iid) or iid or (e.get('Description') or e.get('InterfaceType')),
                                        "kind": 'ec2 instance' if iid else (e.get('InterfaceType') or 'interface'),
                                        "open_to_internet": world_ports(sgs, [g['GroupId'] for g in e.get('Groups', [])])})
        for a in L('ec2-eips', 'Addresses'):
            if not a.get('AssociationId'):
                fp['unassociated'].append({"address": a.get('PublicIp'), "account": acct, "region": r, "name": tag(a)})
        H = lambda name, kind, resource, exposure: fp['hostnames'].append({"name": norm(name), "kind": kind, "account": acct, "region": r, "resource": resource, "exposure": exposure}) if name else None
        for lb in L('elbv2-lbs', 'LoadBalancers'):
            if lb.get('Scheme') == 'internet-facing':
                ls = [f"{x.get('Protocol')}/{x.get('Port')}" for x in load(det / 'elb' / f"listeners-{lb['LoadBalancerName']}.json").get('Listeners', [])]
                H(lb.get('DNSName'), 'load balancer', lb['LoadBalancerName'], ls)
        for lb in L('elb-classic', 'LoadBalancerDescriptions'):
            if lb.get('Scheme') == 'internet-facing':
                H(lb.get('DNSName'), 'classic load balancer', lb['LoadBalancerName'], [f"{x['Listener'].get('Protocol')}/{x['Listener'].get('LoadBalancerPort')}" for x in lb.get('ListenerDescriptions', [])])
        for api in L('apigw-rest', 'items'):
            if 'PRIVATE' not in (api.get('endpointConfiguration') or {}).get('types', []):
                H(f"{api['id']}.execute-api.{r}.amazonaws.com", 'api gateway', api.get('name'), ['HTTPS/443'])
        for api in L('apigwv2', 'Items'):
            H((api.get('ApiEndpoint') or '').split('://')[-1], 'api gateway', api.get('Name'), ['HTTPS/443'])
        for d in L('apigw-domains', 'items'):
            H(d.get('domainName'), 'api gateway custom domain', d.get('domainName'), ['HTTPS/443'])
            for k in ('regionalDomainName', 'distributionDomainName'):
                H(d.get(k), 'api gateway domain target', d.get('domainName'), ['HTTPS/443'])
        for f in sorted((det / 'lambda').glob('urls-*.json')):
            for u in load(f).get('FunctionUrlConfigs', []):
                H((u.get('FunctionUrl') or '').split('://')[-1].rstrip('/'), 'lambda function url', f.stem[5:], [f"HTTPS/443 auth {u.get('AuthType')}"])
        for db in L('rds-instances', 'DBInstances'):
            if db.get('PubliclyAccessible'):
                ep = db.get('Endpoint') or {}
                H(ep.get('Address'), 'public database', db['DBInstanceIdentifier'], [f"tcp/{ep.get('Port')}"])
        for c in L('redshift', 'Clusters'):
            if c.get('PubliclyAccessible'):
                H((c.get('Endpoint') or {}).get('Address'), 'public data warehouse', c.get('ClusterIdentifier'), [f"tcp/{(c.get('Endpoint') or {}).get('Port')}"])
                fp['extra_findings'].append(('public-data-endpoint', 'high', f"Redshift cluster {c.get('ClusterIdentifier')} has a public endpoint", c.get('ClusterIdentifier'), 'PubliclyAccessible = true', raw / 'redshift.json', r, None))
        for d in load(det / 'opensearch-domains.json').get('DomainStatusList', []):
            if d.get('Endpoint'):
                H(d['Endpoint'], 'public search domain', d.get('DomainName'), ['HTTPS/443'])
                fp['extra_findings'].append(('public-data-endpoint', 'high', f"OpenSearch domain {d.get('DomainName')} has a public endpoint", d.get('DomainName'), 'not in a VPC; access depends on the domain policy', det / 'opensearch-domains.json', r, None))
        for f in sorted((det / 'eks').glob('*.json')):
            c = load(f).get('cluster', {})
            v = c.get('resourcesVpcConfig') or {}
            if v.get('endpointPublicAccess'):
                H((c.get('endpoint') or '').split('://')[-1], 'kubernetes api', c.get('name'), [f"HTTPS/443 from {', '.join(v.get('publicAccessCidrs') or [])}"])
                if '0.0.0.0/0' in (v.get('publicAccessCidrs') or []):
                    fp['extra_findings'].append(('k8s-api-public', 'medium', f"EKS cluster {c.get('name')} API is open to the internet", c.get('name'), 'publicAccessCidrs includes 0.0.0.0/0', f, r, None))
        for s in L('transfer', 'Servers'):
            if s.get('EndpointType') == 'PUBLIC':
                H(f"{s.get('ServerId')}.server.transfer.{r}.amazonaws.com", 'file transfer server', s.get('ServerId'), ['SFTP/22'])
        for s in L('apprunner', 'ServiceSummaryList'):
            H(s.get('ServiceUrl'), 'app runner', s.get('ServiceName'), ['HTTPS/443'])
        for a in L('amplify', 'apps'):
            H(a.get('defaultDomain'), 'amplify app', a.get('name'), ['HTTPS/443'])
        for e in L('beanstalk', 'Environments'):
            H(e.get('CNAME'), 'elastic beanstalk', e.get('EnvironmentName'), ['HTTP/HTTPS'])
    for d in load(G / 'cloudfront.json').get('DistributionList', {}).get('Items', []) or []:
        origins = [o.get('DomainName') for o in (d.get('Origins') or {}).get('Items', [])]
        for n in [d.get('DomainName')] + ((d.get('Aliases') or {}).get('Items') or []):
            fp['hostnames'].append({"name": norm(n), "kind": 'cloudfront', "account": acct, "region": 'global', "resource": d.get('Id'),
                                    "exposure": ['HTTPS/443', f"origins: {', '.join(origins)}", f"WAF: {'yes' if d.get('WebACLId') else 'no'}"]})
    for f in sorted((R / 'detail' / 'global' / 's3').glob('*.json')):
        b = load(f)
        if not b:
            continue
        public = ((b.get('policy_status') or {}).get('PolicyStatus') or {}).get('IsPublic')
        region = (b.get('location') or {}).get('LocationConstraint') or 'us-east-1'
        if b.get('website') or public:
            for n in (f"{b['name']}.s3.amazonaws.com", f"{b['name']}.s3-website-{region}.amazonaws.com", f"{b['name']}.s3-website.{region}.amazonaws.com", f"{b['name']}.s3.{region}.amazonaws.com"):
                fp['hostnames'].append({"name": n, "kind": 's3 bucket', "account": acct, "region": region, "resource": b['name'],
                                        "exposure": [('public policy' if public else 'not public by policy') + ('; static website enabled' if b.get('website') else '')]})
    for z in load(G / 'route53-zones.json').get('HostedZones', []):
        if (z.get('Config') or {}).get('PrivateZone'):
            continue
        zid, zname = z['Id'].split('/')[-1], norm(z['Name'])
        recs = load(R / 'detail' / 'global' / 'route53' / f"{zid}.json").get('ResourceRecordSets', [])
        fp['zones'].append({"zone": zname, "account": acct, "provider": "route53", "records": len(recs)})
        for rr in recs:
            vals = [x['Value'] for x in rr.get('ResourceRecords', [])]
            alias = (rr.get('AliasTarget') or {}).get('DNSName')
            fp['records'].append({"zone": zname, "name": norm(rr['Name']).replace('\\052', '*'), "type": rr['Type'], "alias": bool(alias),
                                  "targets": [norm(alias)] if alias else ([norm(v) for v in vals] if rr['Type'] == 'CNAME' else vals), "account": acct})
    for d in load(G / 'domains.json').get('Domains', []):
        fp['domains'].append({"domain": d.get('DomainName'), "expires": str(d.get('Expiry')), "auto_renew": d.get('AutoRenew'), "transfer_lock": d.get('TransferLock'), "account": acct, "registrar": "route53"})
    return fp


def azure_assets(R, meta):
    from check_azure import g, low, nsg_exposure
    acct = meta['account']
    fp = {"addresses": [], "hostnames": [], "records": [], "zones": [], "domains": [], "unassociated": [], "extra_findings": []}
    for s in meta['subscriptions']:
        sub, name = s['id'], s['name']
        raw, det = R / 'raw' / sub, R / 'detail' / sub
        L = lambda f: rows(load(raw / f"{f}.json"))
        nsgs = {low(n['id']): n for n in L('nsgs')}
        subnet_nsg = {low(sn.get('id')): g(sn, 'networkSecurityGroup.id') for v in L('vnets') for sn in g(v, 'subnets') or [] if sn.get('id')}
        nic_of = {}
        nic_sub = {}
        for nic in L('nics'):
            for c in nic.get('ipConfigurations') or []:
                pid = low(g(c, 'publicIPAddress.id') or g(c, 'publicIpAddress.id'))
                if pid:
                    nic_of[pid] = nic
                    nic_sub[pid] = low(g(c, 'subnet.id'))
        vm_name = {low(v['id']): v['name'] for v in L('vms')}
        for p in L('public-ips'):
            cfg = g(p, 'ipConfiguration.id') or ''
            pid = low(p['id'])
            nic = nic_of.get(pid)
            if not cfg and not nic and not g(p, 'natGateway'):
                fp['unassociated'].append({"address": g(p, 'ipAddress'), "account": acct, "region": name, "name": p['name']})
                continue
            ports = []
            if nic:
                nsg_ids = [g(nic, 'networkSecurityGroup.id'), subnet_nsg.get(nic_sub.get(pid))]
                for nsg_id in filter(None, nsg_ids):
                    for r in g(nsgs.get(low(nsg_id), {}), 'securityRules') or []:
                        e = nsg_exposure(r)
                        if e:
                            ports.append(e[1])
                        elif low(g(r, 'direction')) == 'inbound' and low(g(r, 'access')) == 'allow' and low(g(r, 'sourceAddressPrefix')) in ('*', 'internet', '0.0.0.0/0'):
                            ports.append(f"{low(g(r, 'protocol'))}/{g(r, 'destinationPortRange')}")
            held = vm_name.get(low(g(nic, 'virtualMachine.id'))) if nic else None
            m = re.search(r'/providers/Microsoft\.Network/([^/]+)/([^/]+)', cfg, re.I)
            fp['addresses'].append({"address": g(p, 'ipAddress'), "account": acct, "region": name, "held_by": held or (m.group(2) if m else p['name']),
                                    "kind": 'virtual machine' if held else (m.group(1) if m else 'public ip'), "open_to_internet": sorted(set(ports)) or (['see service rules'] if not held else [])})
            if g(p, 'dnsSettings.fqdn'):
                fp['hostnames'].append({"name": norm(g(p, 'dnsSettings.fqdn')), "kind": 'public ip dns label', "account": acct, "region": name, "resource": p['name'], "exposure": []})
        H = lambda n, kind, resource, exposure: fp['hostnames'].append({"name": norm(n.split('://')[-1].rstrip('/')), "kind": kind, "account": acct, "region": name, "resource": resource, "exposure": exposure}) if n else None
        for kind, file in (('app service', 'webapps'), ('function app', 'functionapps')):
            for a in L(file):
                if low(g(a, 'publicNetworkAccess')) != 'disabled':
                    for h in set([g(a, 'defaultHostName')] + list(g(a, 'hostNames') or g(a, 'enabledHostNames') or [])):
                        H(h, kind, a['name'], ['HTTPS/443'] + ([] if g(a, 'httpsOnly') else ['HTTP/80']))
        for sa in L('storage-accounts'):
            pub = [c.get('name') for c in rows(load(det / 'storage' / f"containers-{sa['name']}.json")) if low(g(c, 'publicAccess')) not in ('', 'none')]
            reach = low(g(sa, 'publicNetworkAccess')) != 'disabled' and low(g(sa, 'networkRuleSet.defaultAction') or 'allow') == 'allow'
            for k in ('blob', 'web', 'file', 'dfs'):
                ep = g(sa, f'primaryEndpoints.{k}')
                if ep and (reach or pub):
                    H(ep, 'storage endpoint', sa['name'], [('anonymous containers: ' + ', '.join(pub)) if pub and k == 'blob' else 'reachable from any network; needs a key, SAS or Entra token'])
        for file, kind, fq in (('sql-servers', 'sql server', 'fullyQualifiedDomainName'), ('postgres-flex', 'postgres server', 'fullyQualifiedDomainName'), ('mysql-flex', 'mysql server', 'fullyQualifiedDomainName'),
                               ('cosmos', 'cosmos db', 'documentEndpoint'), ('redis', 'redis cache', 'hostName'), ('servicebus', 'service bus', 'serviceBusEndpoint'), ('eventhubs', 'event hubs', 'serviceBusEndpoint'),
                               ('acr', 'container registry', 'loginServer'), ('apim', 'api management', 'gatewayUrl')):
            for x in L(file):
                pna = low(g(x, 'publicNetworkAccess') or g(x, 'network.publicNetworkAccess') or 'enabled')
                if pna != 'disabled':
                    H(g(x, fq), kind, x['name'], [f"public network access {pna}"])
                    if kind in ('sql server', 'postgres server', 'mysql server', 'cosmos db', 'redis cache'):
                        fw = rows(load(det / kind.split()[0] / f"firewall-{x['name']}.json"))
                        if kind == 'sql server' and not fw:
                            continue      # public endpoint enabled but no firewall rule admits anyone
                        wide_open = any(g(r, 'startIpAddress') == '0.0.0.0' and g(r, 'endIpAddress') == '255.255.255.255' for r in fw)
                        if wide_open and kind in ('sql server', 'postgres server', 'mysql server'):
                            continue      # already reported as critical sql-open-firewall / db-open-firewall in check_azure.py
                        fp['extra_findings'].append(('public-data-endpoint', 'medium', f"[{name}] {kind.title()} {x['name']} has public network access enabled", x['name'],
                                                     f"{g(x, fq)}; firewall rules: {len(fw) if fw else 'not collected / none'}", raw / f"{file}.json", name, {"subscription_id": sub}))
        for kv in rows(load(raw / 'keyvaults.json')):
            d = load(det / 'keyvault' / f"{kv['name']}.json")
            if isinstance(d, dict) and d and low(g(d, 'publicNetworkAccess')) != 'disabled' and low(g(d, 'networkAcls.defaultAction') or 'allow') == 'allow':
                H(g(d, 'vaultUri') or f"{kv['name']}.vault.azure.net", 'key vault', kv['name'], ['reachable from any network; needs an Entra token'])
        for c in L('aks'):
            prof = g(c, 'apiServerAccessProfile') or {}
            if not prof.get('enablePrivateCluster'):
                H(g(c, 'fqdn'), 'kubernetes api', c['name'], [f"HTTPS/443 from {', '.join(prof.get('authorizedIpRanges') or ['anywhere'])}"])
        for c in L('containers'):
            if low(g(c, 'ipAddress.type')) == 'public':
                fp['addresses'].append({"address": g(c, 'ipAddress.ip'), "account": acct, "region": name, "held_by": c['name'], "kind": 'container group',
                                        "open_to_internet": [f"{low(p.get('protocol'))}/{p.get('port')}" for p in g(c, 'ipAddress.ports') or []]})
                H(g(c, 'ipAddress.fqdn'), 'container group', c['name'], [])
        for t in L('traffic-manager'):
            H(g(t, 'dnsConfig.fqdn'), 'traffic manager', t['name'], [])
        for z in L('dns-zones'):
            zname = norm(z['name'])
            recs = rows(load(det / 'dns' / f"records-{z['name']}.json"))
            fp['zones'].append({"zone": zname, "account": acct, "provider": "azure dns", "records": len(recs)})
            for rr in recs:
                typ = (rr.get('type') or '').split('/')[-1]
                nm = zname if rr.get('name') == '@' else f"{rr.get('name')}.{zname}"
                tg = [x.get('ipv4Address') for x in g(rr, 'ARecords') or g(rr, 'aRecords') or []] + [x.get('ipv6Address') for x in g(rr, 'AAAARecords') or g(rr, 'aaaaRecords') or []]
                cn = g(rr, 'CNAMERecord.cname') or g(rr, 'cnameRecord.cname')
                tg += [cn] if cn else []
                tg += [' '.join(x.get('value') or []) for x in g(rr, 'TXTRecords') or g(rr, 'txtRecords') or []]
                tg += [f"{x.get('preference')} {x.get('exchange')}" for x in g(rr, 'MXRecords') or g(rr, 'mxRecords') or []]
                tg += [x.get('nsdname') for x in g(rr, 'NSRecords') or g(rr, 'nsRecords') or []]
                ali = g(rr, 'targetResource.id')
                fp['records'].append({"zone": zname, "name": nm, "type": typ, "alias": bool(ali), "targets": [ali.split('/')[-1]] if ali else [norm(t) if typ == 'CNAME' else t for t in filter(None, tg)], "account": acct})
    for d in rows(load(R / 'raw' / 'tenant' / 'entra' / 'domains.json')):
        fp['domains'].append({"domain": d.get('id'), "account": acct, "registrar": "verified in Entra ID (registrar unknown)", "expires": None, "auto_renew": None})
    return fp


def classify(all_fp):
    """Resolve every DNS target against everything the audited accounts own."""
    own_ip = {a['address']: a for fp in all_fp for a in fp['addresses']}
    free_ip = {a['address'] for fp in all_fp for a in fp['unassociated']}
    own_host = {h['name']: h for fp in all_fp for h in fp['hostnames'] if h['name']}
    own_names = {r['name'] for fp in all_fp for r in fp['records']}
    for fp in all_fp:
        fp['third_parties'], fp['unresolved'] = {}, []
        for r in fp['records']:
            if r['type'] not in ('A', 'AAAA', 'CNAME'):
                continue
            if r['name'].startswith('_') or '._domainkey.' in r['name']:
                continue      # certificate-validation and DKIM records: not reachable services
            verdicts = []
            for t in r['targets']:
                if r['type'] in ('A', 'AAAA') and not r['alias']:
                    if t in own_ip:
                        verdicts.append(('ours', f"{own_ip[t]['kind']} {own_ip[t]['held_by']} ({own_ip[t]['region']})"))
                    elif t in free_ip:
                        verdicts.append(('unattached', 'one of our public addresses, attached to nothing'))
                    elif re.match(r'^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|127\.)', t):
                        verdicts.append(('private', 'private address published in public DNS'))
                    else:
                        verdicts.append(('unknown-address', 'address not held by any audited account'))
                    continue
                t = norm(t)
                if t in own_host:
                    verdicts.append(('ours', f"{own_host[t]['kind']} {own_host[t]['resource']} ({own_host[t]['account']})"))
                elif t in own_names or r.get('alias') and not '.' in t:
                    verdicts.append(('ours', 'another record or resource of ours'))
                else:
                    hit = next(((suf, v) for suf, v in CLOUD.items() if suf in '.' + t), None)
                    if hit:
                        verdicts.append(('unresolved-cloud', f"{hit[1][0]}{' (takeover-prone type)' if hit[1][1] else ''}"))
                    else:
                        vendor = '.'.join(t.split('.')[-2:])
                        fp['third_parties'].setdefault(vendor, []).append(r['name'])
                        verdicts.append(('third-party', vendor))
            r['resolution'] = verdicts
            for kind, why in verdicts:
                if kind in ('unresolved-cloud', 'unknown-address', 'unattached'):
                    fp['unresolved'].append({"name": r['name'], "type": r['type'], "target": ', '.join(r['targets']), "kind": kind, "detail": why})


def email_posture(fp):
    out = []
    for z in fp['zones']:
        zone = z['zone']
        recs = [r for r in fp['records'] if r['zone'] == zone]
        apex_txt = [t for r in recs if r['name'] == zone and r['type'] == 'TXT' for t in r['targets']]
        spf = next((t.strip('"') for t in apex_txt if 'v=spf1' in t), None)
        dmarc = next((t.strip('"') for r in recs if r['name'] == f"_dmarc.{zone}" and r['type'] == 'TXT' for t in r['targets'] if 'v=DMARC1' in t), None)
        pol = (re.search(r'\bp=(\w+)', dmarc or '') or [None, None])[1]
        mx = [t for r in recs if r['name'] == zone and r['type'] == 'MX' for t in r['targets']]
        out.append({"zone": zone, "mx": mx, "spf": spf, "dmarc": dmarc, "dmarc_policy": pol,
                    "dkim_selectors": sorted(r['name'] for r in recs if '._domainkey.' in r['name'])})
    return out


def ports_of(labels):
    out = set()
    for lab in labels:
        for part in str(lab).split(','):
            s = part.strip().lower()
            m = re.match(r'^(tcp|https?|tls|sftp|\*)/(\d+)$', s)
            if m:
                out.add(int(m.group(2)))
            else:
                for pm in re.finditer(r'\((\d{1,5})\)', s):
                    port = int(pm.group(1))
                    if 1 <= port <= 65535:
                        out.add(port)
    return sorted(out)[:12]


def probe(fp):
    """Outside-in check from this machine. Only names and address/port pairs found in evidence."""
    ctx = ssl.create_default_context()

    def resolve(name):
        try:
            return sorted({x[4][0] for x in socket.getaddrinfo(name, None)})
        except socket.gaierror as e:
            return f"does not resolve ({e.args[-1]})"

    def tcp(addr, port):
        try:
            socket.create_connection((addr, port), timeout=3).close()
            return 'open'
        except OSError as e:
            return 'closed/filtered' if isinstance(e, (TimeoutError, ConnectionRefusedError)) else str(e)[:40]

    def tls(host, port=443):
        try:
            with socket.create_connection((host, port), timeout=4) as s, ctx.wrap_socket(s, server_hostname=host) as t:
                c = t.getpeercert()
                return {"version": t.version(), "expires": c.get('notAfter'), "names": [v for k, v in c.get('subjectAltName', []) if k == 'DNS'][:12]}
        except Exception as e:
            return {"error": f"{type(e).__name__}: {str(e)[:80]}"}

    jobs = []
    for a in fp['addresses']:
        for p in ports_of(a['open_to_internet']):
            jobs.append(('tcp', a['address'], p, a))
    names = {r['name'] for r in fp['records'] if r['type'] in ('A', 'AAAA', 'CNAME') and '*' not in r['name']} | {h['name'] for h in fp['hostnames'] if h['name'] and 's3' not in h['kind']}
    res = {"when": time.strftime('%Y-%m-%dT%H:%M:%S%z'), "from": "this workstation", "ports": [], "names": {}}
    with ThreadPoolExecutor(8) as pool:
        for (_, addr, p, a), state in zip(jobs, pool.map(lambda j: tcp(j[1], j[2]), jobs)):
            res['ports'].append({"address": addr, "held_by": a['held_by'], "port": p, "state": state})
        names = sorted(names)
        for n, ips in zip(names, pool.map(resolve, names)):
            res['names'][n] = {"resolves_to": ips}
        live = [n for n in names if isinstance(res['names'][n]['resolves_to'], list)]
        for n, cert in zip(live, pool.map(tls, live)):
            res['names'][n]['tls_443'] = cert
    for u in fp['unresolved']:
        t = norm(u['target'].split(',')[0])
        if u['kind'] == 'unresolved-cloud':
            u['probe'] = resolve(t)
    return res


def main():
    ap = argparse.ArgumentParser(description='Build the public footprint across one or more audit run directories.')
    ap.add_argument('runs', nargs='+', help='audit run directories')
    ap.add_argument('--out', help='optional path for combined footprint JSON')
    ap.add_argument('--probe', action='store_true', help='run active outside-in DNS/TCP/TLS probes (only when explicitly authorized)')
    a = ap.parse_args()
    do_probe, out = a.probe, a.out
    runs = [Path(r).expanduser() for r in a.runs]
    metas = [json.loads((r / 'collect-log.json').read_text(encoding='utf-8')) for r in runs]
    fps = [aws_assets(r, m) if m['provider'] == 'aws' else azure_assets(r, m) for r, m in zip(runs, metas)]
    classify(fps)
    audited = [m['account'] for m in metas]
    for run, meta, fp in zip(runs, metas, fps):
        fp['email'] = email_posture(fp)
        if do_probe:
            fp['probe'] = probe(fp)
        F = Findings(meta['provider'], meta['account'], C)
        scope_note = f"Audited accounts in this pass: {', '.join(audited)}. A target in an account outside that list shows up here too."
        grouped = {}
        for u in fp['unresolved']:
            grouped.setdefault((u['kind'], u['target'], u['detail'], u.get('probe') if isinstance(u.get('probe'), str) else None), []).append(u['name'])
        for (kind, target, detail, gone), names in grouped.items():
            ev = f"{', '.join(sorted(names))} -> {target}. " + (f"Target {gone}. " if gone else '') + scope_note
            if kind == 'unresolved-cloud':
                prone = 'takeover-prone' in detail
                F.add('dns-dangling', 'high' if gone and prone else 'medium', f"{len(names)} DNS name(s) point at a {detail.split(' (')[0]} resource not found in any audited account: {target}", target, ev, run / 'footprint.json')
            else:
                F.add('dns-dead-address', 'medium' if kind == 'unknown-address' else 'low', f"{len(names)} DNS name(s) point at {target}: {detail}", target, ev, run / 'footprint.json')
        weak = []
        for e in fp['email']:
            gaps = [g for g, bad in (('no SPF', not e['spf']), ('no DMARC', not e['dmarc']), (f"DMARC p={e['dmarc_policy']}", e['dmarc'] and e['dmarc_policy'] == 'none'),
                                     ('SPF ends in +all or ?all', bool(e['spf']) and re.search(r'[+?]all', e['spf']))) if bad]
            if gaps:
                weak.append((e, gaps))
        hard = [(e, g) for e, g in weak if 'no DMARC' in g or 'no SPF' in g]
        if weak:
            F.add('email-spoofing', 'medium' if hard else 'low', f"{len(weak)} of {len(fp['email'])} public DNS zone(s) can be spoofed in email", 'email-domains',
                  '; '.join(f"{e['zone']} ({'sends mail' if e['mx'] else 'no MX'}): {', '.join(g)}" for e, g in weak), run / 'footprint.json')
        for d in fp['domains']:
            left = days_since(d.get('expires'))
            if d.get('auto_renew') is False or (left is not None and -left < 60):
                F.add('domain-expiry', 'high' if left is not None and -left < 30 else 'medium', f"Domain {d['domain']}: " + ('auto-renew is off' if d.get('auto_renew') is False else '') +
                      (f" expires in {-left} days" if left is not None and -left < 60 else ''), d['domain'], f"expiry {d.get('expires')}; transfer lock {d.get('transfer_lock')}", run / 'footprint.json')
        if fp['unassociated']:
            F.add('eip-unassociated', 'low', f"{len(fp['unassociated'])} public address(es) are attached to nothing", 'public-addresses', ', '.join(f"{u['address']} ({u['region']})" for u in fp['unassociated']), run / 'footprint.json')
        wild = sorted({r['name'] for r in fp['records'] if r['name'].startswith('*.') and r['type'] in ('A', 'AAAA', 'CNAME')})
        if wild:
            F.add('wildcard-dns', 'low', f"{len(wild)} wildcard DNS record(s)", 'wildcard-dns', ', '.join(wild), run / 'footprint.json')
        for check, sev, title, res, detail, file, region, extra in fp.pop('extra_findings'):
            F.add(check, sev, title, res, detail, file, region, extra=extra)
        fp['summary'] = {"public_addresses": len(fp['addresses']), "addresses_with_non_web_ports_open": sum(1 for a in fp['addresses'] if any(not re.search(r'/(80|443)$', p) for p in a['open_to_internet'])),
                         "public_hostnames": len({h['name'] for h in fp['hostnames']}), "public_dns_zones": len(fp['zones']),
                         "dns_records": len(fp['records']), "registered_domains": len(fp['domains']), "third_party_services": len(fp['third_parties']),
                         "unresolved_dns_targets": len(fp['unresolved']), "unattached_addresses": len(fp['unassociated'])}
        (run / 'footprint.json').write_text(json.dumps({"provider": meta['provider'], "account": meta['account'], "collected": meta['finished'], **fp}, indent=1, default=str), encoding='utf-8')
        print(f"\n== {meta['provider']} {meta['account']}: " + ', '.join(f"{v} {k.replace('_', ' ')}" for k, v in fp['summary'].items()))
        F.write(run / 'footprint-findings.json')
        for u in fp['unresolved'][:15]:
            print(f"  unresolved: {u['name']} -> {u['target'][:70]}  [{u['detail']}]")
        tp = sorted(fp['third_parties'].items(), key=lambda kv: -len(kv[1]))[:15]
        if tp:
            print('  third parties our names point at: ' + ', '.join(f"{k} ({len(v)})" for k, v in tp))
    if out:
        Path(out).expanduser().write_text(json.dumps({"accounts": audited, "footprints": [{"account": m['account'], "provider": m['provider'], **fp} for m, fp in zip(metas, fps)]}, indent=1, default=str), encoding='utf-8')


if __name__ == '__main__':
    main()

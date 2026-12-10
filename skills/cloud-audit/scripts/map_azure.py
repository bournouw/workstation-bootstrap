#!/usr/bin/env python3
"""Build the Azure topology model from a collect_azure.py run directory.

usage: map_azure.py <run-dir>      writes <run-dir>/topology.json and prints a summary

Same contract as map_aws.py: this is what configuration proves (hierarchy,
networks, placement, peering, entry points). What applications call at run
time is added by the analyst from code and marked as inferred.
"""
import json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import load  # noqa: E402
from check_azure import rows, g, low, nsg_exposure  # noqa: E402


def sub_map(R, sub, name, entry):
    raw, det = R / 'raw' / sub, R / 'detail' / sub
    L = lambda f: rows(load(raw / f"{f}.json"))
    types = {}
    for r in L('resources'):
        types[r.get('type')] = types.get(r.get('type'), 0) + 1
    nsgs = {low(n['id']): n for n in L('nsgs')}

    def open_ports(nsg_id):
        out = []
        for r in g(nsgs.get(low(nsg_id), {}), 'securityRules') or []:
            e = nsg_exposure(r)
            if e:
                out.append(e[1])
            elif low(g(r, 'direction')) == 'inbound' and low(g(r, 'access')) == 'allow' and low(g(r, 'sourceAddressPrefix')) in ('*', 'internet', '0.0.0.0/0'):
                out.append(f"{low(g(r, 'protocol'))}/{g(r, 'destinationPortRange')}")
        return sorted(set(out))

    subnet_nsg = {low(s.get('id')): g(s, 'networkSecurityGroup.id') for v in L('vnets') for s in g(v, 'subnets') or [] if s.get('id')}
    pips = {low(p['id']): p for p in L('public-ips')}
    vms = {low(v['id']): v for v in L('vms')}
    subnet_res = {}
    for nic in L('nics'):
        vm = vms.get(low(g(nic, 'virtualMachine.id')), {})
        for c in nic.get('ipConfigurations') or []:
            pip = pips.get(low(g(c, 'publicIPAddress.id') or g(c, 'publicIpAddress.id')), {})
            sub_id = low(g(c, 'subnet.id'))
            item = {"kind": "vm" if vm else "nic", "name": vm.get('name') or nic['name'], "size": g(vm, 'hardwareProfile.vmSize'), "state": vm.get('powerState'),
                    "zones": vm.get('zones'), "private_ip": g(c, 'privateIPAddress') or g(c, 'privateIpAddress'), "public_ip": g(pip, 'ipAddress'),
                    "nsg": (g(nic, 'networkSecurityGroup.id') or '').split('/')[-1] or None}
            subnet_res.setdefault(sub_id, []).append(item)
            if pip:
                ports = sorted(set(open_ports(g(nic, 'networkSecurityGroup.id')) + open_ports(subnet_nsg.get(sub_id))))
                entry.append({"kind": "vm public address", "subscription": name, "name": item['name'], "address": item['public_ip'],
                              "open_to_internet": ports or ["no inbound allow rules"]})
    for pe in L('private-endpoints'):
        tgt = [low(g(c, 'privateLinkServiceId')).split('/')[-1] for c in (g(pe, 'privateLinkServiceConnections') or [])]
        subnet_res.setdefault(low(g(pe, 'subnet.id')), []).append({"kind": "private endpoint", "name": pe['name'], "target": tgt})
    vnets, peerings = [], []
    for v in L('vnets'):
        subs = []
        for s in g(v, 'subnets') or []:
            nsg_id = g(s, 'networkSecurityGroup.id')
            subs.append({"name": s['name'], "cidr": g(s, 'addressPrefix') or g(s, 'addressPrefixes'), "nsg": (nsg_id or '').split('/')[-1] or None,
                         "route_table": (g(s, 'routeTable.id') or '').split('/')[-1] or None, "nat_gateway": bool(g(s, 'natGateway')),
                         "delegations": [g(d, 'serviceName') for d in g(s, 'delegations') or []],
                         "nsg_open_to_internet": open_ports(nsg_id) if nsg_id else [], "resources": subnet_res.get(low(s.get('id')), [])})
        vnets.append({"name": v['name'], "location": v.get('location'), "cidr": g(v, 'addressSpace.addressPrefixes'), "subnets": subs,
                      "dns_servers": g(v, 'dhcpOptions.dnsServers') or []})
        for p in g(v, 'virtualNetworkPeerings') or []:
            peerings.append({"type": "vnet peering", "from": v['name'], "to": (g(p, 'remoteVirtualNetwork.id') or '').split('/subscriptions/')[-1],
                             "state": g(p, 'peeringState'), "forwarded_traffic": g(p, 'allowForwardedTraffic'), "gateway_transit": g(p, 'allowGatewayTransit')})
    links = peerings + [{"type": f.stem.split('-')[0], "name": load(f).get('name'), "detail": {k: g(load(f), k) for k in ('gatewayType', 'vpnType', 'connectionType', 'connectionStatus', 'sku') if g(load(f), k)}}
                        for f in sorted((det / 'network').glob('*.json')) if not f.name.startswith('flow-logs-')]
    for gw in L('app-gateways'):
        entry.append({"kind": "application gateway", "subscription": name, "name": gw['name'], "address": "frontend public IP",
                      "open_to_internet": [f"{g(x, 'protocol')}/{(g(x, 'frontendPort.id') or '').split('/')[-1]}" for x in g(gw, 'httpListeners') or []] + [f"WAF: {'yes' if g(gw, 'webApplicationFirewallConfiguration') or g(gw, 'firewallPolicy') else 'no'}"]})
    for lb in L('lbs'):
        if any(g(f, 'publicIPAddress') or g(f, 'publicIpAddress') for f in g(lb, 'frontendIPConfigurations') or g(lb, 'frontendIpConfigurations') or []):
            entry.append({"kind": "public load balancer", "subscription": name, "name": lb['name'], "address": "frontend public IP",
                          "open_to_internet": [f"{g(r, 'protocol')}/{g(r, 'frontendPort')}" for r in g(lb, 'loadBalancingRules') or []]})
    apps = []
    for kind in ('webapps', 'functionapps'):
        for a in L(kind):
            app_kind = "app service" if kind == 'webapps' else "function app"
            apps.append({"kind": app_kind, "name": a['name'], "location": a.get('location'), "state": g(a, 'state'),
                         "hostname": g(a, 'defaultHostName'), "https_only": g(a, 'httpsOnly'),
                         "public_network": g(a, 'publicNetworkAccess'),
                         "vnet_subnet": (g(a, 'virtualNetworkSubnetId') or '').split('/')[-1] or None,
                         "identity": (a.get('identity') or {}).get('type')})
            if low(g(a, 'publicNetworkAccess')) != 'disabled':
                entry.append({"kind": app_kind, "subscription": name, "name": a['name'], "address": g(a, 'defaultHostName'),
                              "open_to_internet": ["HTTPS" + ('' if g(a, 'httpsOnly') else ' and HTTP'), f"state {g(a, 'state')}"]})
    for s in L('sql-servers'):
        fw = rows(load(det / 'sql' / f"firewall-{s['name']}.json"))
        if low(g(s, 'publicNetworkAccess')) != 'disabled':
            entry.append({"kind": "sql server public endpoint", "subscription": name, "name": s['name'], "address": g(s, 'fullyQualifiedDomainName'),
                          "open_to_internet": [f"{r.get('name')}: {g(r, 'startIpAddress')}-{g(r, 'endIpAddress')}" for r in fw] or ["no firewall rules (blocked)"]})
    for sa in L('storage-accounts'):
        pub = [c.get('name') for c in rows(load(det / 'storage' / f"containers-{sa['name']}.json")) if low(g(c, 'publicAccess')) not in ('', 'none')]
        if pub:
            entry.append({"kind": "public storage container", "subscription": name, "name": sa['name'], "address": g(sa, 'primaryEndpoints.blob'), "open_to_internet": pub})
    for c in L('aks'):
        if not (g(c, 'apiServerAccessProfile') or {}).get('enablePrivateCluster'):
            entry.append({"kind": "aks api server", "subscription": name, "name": c['name'], "address": g(c, 'fqdn'), "open_to_internet": [f"authorized ranges: {(g(c, 'apiServerAccessProfile') or {}).get('authorizedIpRanges') or 'none'}"]})
    for f in ('front-door', 'cdn', 'apim'):
        for x in L(f):
            entry.append({"kind": f, "subscription": name, "name": x.get('name'), "address": g(x, 'gatewayUrl') or g(x, 'frontDoorId') or '', "open_to_internet": ["edge service; trace its origins"]})
    data = {k: [{"name": x.get('name'), "location": x.get('location'), "sku": g(x, 'sku.name'), "public_network": g(x, 'publicNetworkAccess')} for x in L(k)]
            for k in ('storage-accounts', 'sql-servers', 'postgres-flex', 'mysql-flex', 'cosmos', 'redis', 'keyvaults', 'servicebus', 'eventhubs', 'acr')}
    ras = L('role-assignments')
    return {"subscription": name, "id": sub, "resource_groups": len(L('resource-groups')), "resource_types": dict(sorted(types.items(), key=lambda kv: -kv[1])),
            "locations": sorted({r.get('location') for r in L('resources') if r.get('location')}), "vnets": vnets, "private_links": links,
            "data_services": {k: v for k, v in data.items() if v},
            "apps": apps,
            "compute": {"vms": len(vms), "web_apps": len(L('webapps')), "function_apps": len(L('functionapps')), "aks_clusters": len(L('aks')), "container_groups": len(L('containers'))},
            "access": {"role_assignments": len(ras), "owners": sorted({a.get('principalName') or a.get('principalId') for a in ras if a.get('roleDefinitionName') == 'Owner'})},
            "secure_score": [{"name": s.get('name'), "percentage": g(s, 'score.percentage') if g(s, 'score.percentage') is not None else g(s, 'percentage')} for s in L('defender-secure-scores')]}


def main():
    R = Path(sys.argv[1]).expanduser()
    meta = json.loads((R / 'collect-log.json').read_text(encoding='utf-8'))
    T, entry = R / 'raw' / 'tenant', []
    subs = [sub_map(R, s['id'], s['name'], entry) for s in meta['subscriptions']]
    E = T / 'entra'
    roles = {r.get('displayName'): len(r.get('members') or []) for r in rows(load(E / 'directory-roles.json')) if r.get('members')}
    topo = {"provider": "azure", "account": meta['account'], "collected": meta['finished'],
            "tenant": {"domains": [d.get('id') for d in rows(load(E / 'domains.json'))],
                       "management_groups": [{"name": m.get('displayName'), "id": m.get('name')} for m in rows(load(T / 'management-groups.json'))],
                       "subscriptions": [{"name": s.get('name'), "id": s.get('id'), "state": s.get('state')} for s in rows(load(T / 'subscriptions.json'))]},
            "identity": {"security_defaults": load(E / 'security-defaults.json').get('isEnabled') if isinstance(load(E / 'security-defaults.json'), dict) else None,
                         "conditional_access_policies": [{"name": p.get('displayName'), "state": p.get('state')} for p in rows(load(E / 'ca-policies.json'))],
                         "directory_role_members": roles, "guests": len(rows(load(E / 'guests.json'))), "app_registrations": len(rows(load(E / 'applications.json')))},
            "entry_points": entry, "subscriptions": subs, "coverage_gaps": meta.get('problems', [])}
    (R / 'topology.json').write_text(json.dumps(topo, indent=1, default=str), encoding='utf-8')
    print(f"topology -> {R / 'topology.json'}")
    for s in subs:
        print(f"  {s['subscription']}: {sum(s['resource_types'].values())} resources of {len(s['resource_types'])} types, {len(s['vnets'])} vnets, "
              f"{sum(len(v['subnets']) for v in s['vnets'])} subnets, {len(s['private_links'])} peerings/gateways")
    print(f"  entry points from the internet: {len(entry)}")
    for e in entry[:40]:
        print(f"    {e['kind']:28} {str(e['name'])[:30]:30} {', '.join(map(str, e['open_to_internet']))[:90]}")
    print(f"  coverage gaps: {len(topo['coverage_gaps'])}")


if __name__ == '__main__':
    main()

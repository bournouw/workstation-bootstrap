#!/usr/bin/env python3
"""Build the AWS topology model from a collect_aws.py run directory.

usage: map_aws.py <run-dir>      writes <run-dir>/topology.json and prints a summary

topology.json holds what the configuration proves: which services are in use,
how the networks are laid out, what sits where, which paths the security groups
and integrations allow, and every way in from the internet. It cannot see what
the applications actually call; the analyst adds that from code and marks it as
inferred (see SKILL.md, "Map").
"""
import json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import load, aslist  # noqa: E402


def tag(o, k='Name'):
    return next((t['Value'] for t in o.get('Tags') or [] if t['Key'] == k), None)


def count(d):
    """Number of items in a collected list response (the first list-valued key)."""
    if isinstance(d, dict):
        for v in d.values():
            if isinstance(v, list):
                return len(v)
    return 0


def region_map(R, r, entry):
    raw, det = R / 'raw' / r, R / 'detail' / r
    L = lambda f, k: load(raw / f"{f}.json").get(k, [])
    rts = L('ec2-route-tables', 'RouteTables')

    def routes_for(subnet_id, vpc_id):
        rt = next((t for t in rts if any(a.get('SubnetId') == subnet_id for a in t.get('Associations', []))), None) \
            or next((t for t in rts if t['VpcId'] == vpc_id and any(a.get('Main') for a in t.get('Associations', []))), {})
        return rt.get('Routes', [])

    flow = {f['ResourceId'] for f in L('ec2-flowlogs', 'FlowLogs')}
    vpcs = {}
    for v in L('ec2-vpcs', 'Vpcs'):
        vpcs[v['VpcId']] = {"id": v['VpcId'], "name": tag(v), "cidr": v.get('CidrBlock'), "default": v.get('IsDefault'),
                            "flow_logs": v['VpcId'] in flow, "subnets": [], "internet_gateway": None, "nat_gateways": [],
                            "endpoints": [], "resources": 0}
    subnet_idx = {}
    for s in L('ec2-subnets', 'Subnets'):
        rs = routes_for(s['SubnetId'], s['VpcId'])
        default = next((x for x in rs if x.get('DestinationCidrBlock') == '0.0.0.0/0'), {})
        via = default.get('GatewayId') or default.get('NatGatewayId') or default.get('TransitGatewayId') or default.get('NetworkInterfaceId')
        sub = {"id": s['SubnetId'], "name": tag(s), "az": s['AvailabilityZone'], "cidr": s['CidrBlock'],
               "public": bool(via and via.startswith('igw-')), "default_route": via, "resources": []}
        subnet_idx[s['SubnetId']] = sub
        vpcs.get(s['VpcId'], {"subnets": []})['subnets'].append(sub)
    for g in L('ec2-igws', 'InternetGateways'):
        for a in g.get('Attachments', []):
            if a.get('VpcId') in vpcs: vpcs[a['VpcId']]['internet_gateway'] = g['InternetGatewayId']
    for n in L('ec2-natgws', 'NatGateways'):
        if n.get('VpcId') in vpcs and n.get('State') == 'available':
            vpcs[n['VpcId']]['nat_gateways'].append({"id": n['NatGatewayId'], "subnet": n.get('SubnetId')})
    for e in L('ec2-vpc-endpoints', 'VpcEndpoints'):
        if e.get('VpcId') in vpcs: vpcs[e['VpcId']]['endpoints'].append({"service": e.get('ServiceName'), "type": e.get('VpcEndpointType')})

    sgs = {g['GroupId']: g for g in L('ec2-sgs', 'SecurityGroups')}

    def world_ports(gids):
        out = []
        for gid in gids:
            for p in sgs.get(gid, {}).get('IpPermissions', []):
                if any(x.get('CidrIp') == '0.0.0.0/0' for x in p.get('IpRanges', [])) or any(x.get('CidrIpv6') == '::/0' for x in p.get('Ipv6Ranges', [])):
                    lo, hi, pr = p.get('FromPort'), p.get('ToPort'), p.get('IpProtocol')
                    out.append('all' if pr == '-1' else (f"{pr}/{lo}" if lo == hi else f"{pr}/{lo}-{hi}"))
        return sorted(set(out))

    def place(subnet_id, item):
        if subnet_id in subnet_idx:
            subnet_idx[subnet_id]['resources'].append(item)

    azs = {}
    for res in L('ec2-instances', 'Reservations'):
        for i in res.get('Instances', []):
            gids = [g['GroupId'] for g in i.get('SecurityGroups', [])]
            item = {"kind": "ec2", "id": i['InstanceId'], "name": tag(i), "state": i['State']['Name'], "type": i.get('InstanceType'),
                    "private_ip": i.get('PrivateIpAddress'), "public_ip": i.get('PublicIpAddress'), "security_groups": gids,
                    "role": (i.get('IamInstanceProfile') or {}).get('Arn', '').split('/')[-1] or None}
            place(i.get('SubnetId'), item)
            if item['state'] == 'running':
                azs[i['Placement']['AvailabilityZone']] = azs.get(i['Placement']['AvailabilityZone'], 0) + 1
                if item['public_ip']:
                    entry.append({"kind": "ec2 public address", "region": r, "name": item['name'] or item['id'], "address": item['public_ip'],
                                  "open_to_internet": world_ports(gids)})
    for db in L('rds-instances', 'DBInstances'):
        item = {"kind": "rds", "id": db['DBInstanceIdentifier'], "engine": f"{db.get('Engine')} {db.get('EngineVersion')}", "multi_az": db.get('MultiAZ'),
                "public": db.get('PubliclyAccessible'), "az": db.get('AvailabilityZone'), "security_groups": [g['VpcSecurityGroupId'] for g in db.get('VpcSecurityGroups', [])]}
        subs = [s['SubnetIdentifier'] for s in (db.get('DBSubnetGroup') or {}).get('Subnets', []) if (s.get('SubnetAvailabilityZone') or {}).get('Name') == db.get('AvailabilityZone')]
        place(subs[0] if subs else None, item)
        if item['public']:
            entry.append({"kind": "rds public endpoint", "region": r, "name": item['id'], "address": (db.get('Endpoint') or {}).get('Address'), "open_to_internet": world_ports(item['security_groups'])})
    lbs = []
    for lb in L('elbv2-lbs', 'LoadBalancers'):
        ls = [f"{x.get('Protocol')}/{x.get('Port')}" for x in load(det / 'elb' / f"listeners-{lb['LoadBalancerName']}.json").get('Listeners', [])]
        item = {"kind": "load balancer", "id": lb['LoadBalancerName'], "type": lb.get('Type'), "scheme": lb.get('Scheme'), "dns": lb.get('DNSName'),
                "listeners": ls, "subnets": [z.get('SubnetId') for z in lb.get('AvailabilityZones', [])], "security_groups": lb.get('SecurityGroups', []), "arn": lb['LoadBalancerArn']}
        lbs.append(item)
        for z in item['subnets']:
            place(z, {"kind": "load balancer", "id": item['id'], "scheme": item['scheme']})
        if lb.get('Scheme') == 'internet-facing':
            entry.append({"kind": "load balancer", "region": r, "name": item['id'], "address": item['dns'], "open_to_internet": ls})
    lb_targets = []
    for tg in L('elbv2-tgs', 'TargetGroups'):
        th = load(det / 'elb' / f"targets-{tg['TargetGroupName']}.json").get('TargetHealthDescriptions', [])
        lb_targets.append({"target_group": tg['TargetGroupName'], "port": tg.get('Port'), "protocol": tg.get('Protocol'), "type": tg.get('TargetType'),
                           "load_balancers": [a.split('/')[-2] for a in tg.get('LoadBalancerArns', [])],
                           "targets": [f"{t['Target']['Id']}:{t['Target'].get('Port')} ({(t.get('TargetHealth') or {}).get('State')})" for t in th]})
    ecs = []
    for f in sorted((det / 'ecs').glob('services-*.json')):
        for s in load(f).get('services', []):
            net = (s.get('networkConfiguration') or {}).get('awsvpcConfiguration') or {}
            td_key = s['taskDefinition'].split('/')[-1]
            td_doc = load(det / 'ecs' / f"taskdef-{td_key.replace(':', '_')}.json").get('taskDefinition', {})
            containers = [{"name": c.get('name'), "image": c.get('image'),
                           "ports": [p.get('containerPort') for p in c.get('portMappings') or [] if p.get('containerPort')],
                           "env_names": sorted(e.get('name') for e in c.get('environment') or [] if e.get('name')),
                           "secret_names": sorted(sec.get('name') for sec in c.get('secrets') or [] if sec.get('name'))}
                          for c in td_doc.get('containerDefinitions') or []]
            item = {"kind": "ecs service", "id": s['serviceName'], "cluster": s['clusterArn'].split('/')[-1], "launch": s.get('launchType') or 'capacity-provider',
                    "desired": s.get('desiredCount'), "running": s.get('runningCount'), "task_definition": td_key,
                    "task_role": (td_doc.get('taskRoleArn') or '').split('/')[-1] or None,
                    "containers": containers,
                    "subnets": net.get('subnets', []), "security_groups": net.get('securityGroups', []), "public_ip": net.get('assignPublicIp') == 'ENABLED',
                    "target_groups": [x.get('targetGroupArn', '').split('/')[-2] for x in s.get('loadBalancers', []) if x.get('targetGroupArn')]}
            ecs.append(item)
            for z in item['subnets']:
                place(z, {"kind": "ecs service", "id": item['id'], "desired": item['desired']})
            if item['public_ip'] and world_ports(item['security_groups']):
                entry.append({"kind": "ecs tasks with public addresses", "region": r, "name": item['id'], "address": "task public IPs", "open_to_internet": world_ports(item['security_groups'])})
    lambdas = []
    for fn in L('lambda-functions', 'Functions'):
        vc = fn.get('VpcConfig') or {}
        lambdas.append({"id": fn['FunctionName'], "runtime": fn.get('Runtime'), "handler": fn.get('Handler'),
                        "role": fn.get('Role', '').split('/')[-1], "vpc": vc.get('VpcId') or None,
                        "subnets": vc.get('SubnetIds', []), "security_groups": vc.get('SecurityGroupIds', []),
                        "env_names": sorted(((fn.get('Environment') or {}).get('Variables') or {}).keys())})
        for z in vc.get('SubnetIds', []):
            place(z, {"kind": "lambda", "id": fn['FunctionName']})
        for u in load(det / 'lambda' / f"urls-{fn['FunctionName']}.json").get('FunctionUrlConfigs', []):
            entry.append({"kind": "lambda function URL", "region": r, "name": fn['FunctionName'], "address": u.get('FunctionUrl'), "open_to_internet": [f"auth {u.get('AuthType')}"]})
    caches = [{"id": c.get('ReplicationGroupId'), "kind": "elasticache", "failover": c.get('AutomaticFailover'), "nodes": len(c.get('MemberClusters', []))} for c in L('elasticache-repl', 'ReplicationGroups')] + \
             [{"id": c.get('ServerlessCacheName'), "kind": "elasticache serverless", "engine": c.get('Engine'), "subnets": c.get('SubnetIds'), "security_groups": c.get('SecurityGroupIds')} for c in L('elasticache-serverless', 'ServerlessCaches')]
    api_gateways = []
    for api in L('apigw-rest', 'items'):
        types = (api.get('endpointConfiguration') or {}).get('types', [])
        api_gateways.append({"id": api['id'], "name": api.get('name'), "protocol": "REST", "endpoint_types": types})
        if 'PRIVATE' not in types:
            entry.append({"kind": "API Gateway (REST)", "region": r, "name": api.get('name'), "address": f"{api['id']}.execute-api.{r}.amazonaws.com", "open_to_internet": ["HTTPS; see authorizers"]})
    for api in L('apigwv2', 'Items'):
        routes = load(det / 'apigw' / f"v2-routes-{api['ApiId']}.json").get('Items', [])
        ints = {i.get('IntegrationId'): i for i in load(det / 'apigw' / f"v2-integrations-{api['ApiId']}.json").get('Items', [])}
        route_map = [{"route": x.get('RouteKey'), "auth": x.get('AuthorizationType', 'NONE'),
                      "target": (ints.get((x.get('Target') or '').split('/')[-1], {}).get('IntegrationUri') or '')[-90:]} for x in routes]
        api_gateways.append({"id": api['ApiId'], "name": api.get('Name'), "protocol": api.get('ProtocolType'),
                             "endpoint": api.get('ApiEndpoint'), "routes": route_map})
        noauth = sum(1 for x in routes if x.get('AuthorizationType', 'NONE') == 'NONE')
        entry.append({"kind": f"API Gateway ({api.get('ProtocolType')})", "region": r, "name": api.get('Name'), "address": api.get('ApiEndpoint'),
                      "open_to_internet": [f"{len(routes)} routes, {noauth} with no gateway authorizer"]})

    # flows the configuration allows or wires up
    edges = []
    for gid, g in sgs.items():
        for p in g.get('IpPermissions', []):
            for pair in p.get('UserIdGroupPairs', []):
                lo, hi, pr = p.get('FromPort'), p.get('ToPort'), p.get('IpProtocol')
                edges.append({"type": "security-group allows", "from": pair.get('GroupId'), "to": gid, "ports": 'all' if pr == '-1' else (f"{pr}/{lo}" if lo == hi else f"{pr}/{lo}-{hi}"),
                              "from_name": sgs.get(pair.get('GroupId'), {}).get('GroupName'), "to_name": g.get('GroupName'), "self": pair.get('GroupId') == gid})
    for m in L('lambda-esm', 'EventSourceMappings'):
        edges.append({"type": "event source", "from": (m.get('EventSourceArn') or '').split(':', 2)[-1], "to": 'lambda:' + (m.get('FunctionArn') or '').split(':')[-1], "state": m.get('State')})
    for s in L('sns-subscriptions', 'Subscriptions'):
        edges.append({"type": "sns subscription", "from": 'sns:' + s.get('TopicArn', '').split(':')[-1], "to": f"{s.get('Protocol')}:{(s.get('Endpoint') or '').split(':')[-1][-60:]}"})
    for f in sorted((det / 'events').glob('targets-*.json')):
        for t in load(f).get('Targets', []):
            edges.append({"type": "eventbridge rule", "from": 'rule:' + f.stem[len('targets-'):], "to": t.get('Arn', '').split(':', 2)[-1]})
    for f in sorted((det / 'apigw').glob('v2-integrations-*.json')):
        for i in load(f).get('Items', []):
            edges.append({"type": "api integration", "from": 'apigw:' + f.stem[len('v2-integrations-'):], "to": (i.get('IntegrationUri') or '')[-90:], "kind": i.get('IntegrationType')})
    links = [{"type": "vpc peering", "id": p['VpcPeeringConnectionId'], "status": (p.get('Status') or {}).get('Code'),
              "a": f"{p['RequesterVpcInfo'].get('OwnerId')}/{p['RequesterVpcInfo'].get('VpcId')} {p['RequesterVpcInfo'].get('CidrBlock')}",
              "b": f"{p['AccepterVpcInfo'].get('OwnerId')}/{p['AccepterVpcInfo'].get('VpcId')} {p['AccepterVpcInfo'].get('CidrBlock')}"} for p in L('ec2-peering', 'VpcPeeringConnections')] + \
            [{"type": "transit gateway attachment", "id": a.get('TransitGatewayAttachmentId'), "resource": a.get('ResourceId'), "kind": a.get('ResourceType')} for a in L('ec2-tgw-attachments', 'TransitGatewayAttachments')] + \
            [{"type": "site-to-site vpn", "id": v.get('VpnConnectionId'), "state": v.get('State'), "customer_gateway": v.get('CustomerGatewayId')} for v in L('ec2-vpn', 'VpnConnections')] + \
            [{"type": "direct connect", "id": c.get('connectionId'), "state": c.get('connectionState')} for c in L('dx', 'connections')]
    for v in vpcs.values():
        v['resources'] = sum(len(s['resources']) for s in v['subnets'])
    services = {f.stem: count(load(f)) for f in sorted(raw.glob('*.json')) if count(load(f))}
    return {"region": r, "services_in_use": services, "vpcs": list(vpcs.values()), "load_balancers": lbs, "load_balancer_targets": lb_targets,
            "api_gateways": api_gateways, "ecs_services": ecs, "lambda_functions": lambdas, "caches": caches, "allowed_flows": edges, "private_links": links,
            "running_instances_by_az": azs,
            "security_groups": [{"id": g['GroupId'], "name": g.get('GroupName'), "vpc": g.get('VpcId'), "open_to_internet": world_ports([g['GroupId']])} for g in sgs.values()]}


def main():
    R = Path(sys.argv[1]).expanduser()
    meta = json.loads((R / 'collect-log.json').read_text(encoding='utf-8'))
    G = R / 'raw' / 'global'
    entry = []
    regions = [region_map(R, r, entry) for r in meta['regions_in_use']]
    for d in load(G / 'cloudfront.json').get('DistributionList', {}).get('Items', []) or []:
        entry.append({"kind": "CloudFront distribution", "region": "global", "name": d.get('Id'), "address": ', '.join((d.get('Aliases') or {}).get('Items', []) or [d.get('DomainName')]),
                      "open_to_internet": ["origins: " + ', '.join(o.get('DomainName', '') for o in (d.get('Origins') or {}).get('Items', [])), f"WAF: {'yes' if d.get('WebACLId') else 'no'}"]})
    for f in sorted((R / 'detail' / 'global' / 's3').glob('*.json')):
        b = load(f)
        if ((b.get('policy_status') or {}).get('PolicyStatus') or {}).get('IsPublic'):
            entry.append({"kind": "public S3 bucket", "region": "global", "name": b['name'], "address": f"s3://{b['name']}", "open_to_internet": ["bucket policy is public"]})
    dns = []
    for f in sorted((R / 'detail' / 'global' / 'route53').glob('*.json')):
        for rr in load(f).get('ResourceRecordSets', []):
            if rr.get('Type') in ('A', 'AAAA', 'CNAME'):
                dns.append({"name": rr['Name'], "type": rr['Type'], "target": (rr.get('AliasTarget') or {}).get('DNSName') or ', '.join(x['Value'] for x in rr.get('ResourceRecords', []))})
    auth = load(G / 'iam-auth-details.json')
    topo = {"provider": "aws", "account": meta['account'], "collected": meta['finished'], "regions_enabled": len(meta['regions_enabled']),
            "regions_in_use": meta['regions_in_use'],
            "organization": {"id": load(G / 'org.json').get('Organization', {}).get('Id'), "management_account": load(G / 'org.json').get('Organization', {}).get('MasterAccountId'),
                             "accounts": [{"id": a['Id'], "name": a['Name'], "status": a.get('Status')} for a in load(G / 'org-accounts.json').get('Accounts', [])]},
            "identity": {"iam_users": len(auth.get('UserDetailList', [])), "roles": len(auth.get('RoleDetailList', [])), "groups": len(auth.get('GroupDetailList', [])),
                         "customer_policies": len(auth.get('Policies', [])), "saml_providers": count(load(G / 'iam-saml.json')), "oidc_providers": count(load(G / 'iam-oidc.json'))},
            "global_services": {"s3_buckets": count(load(G / 's3-buckets.json')), "cloudfront_distributions": len(load(G / 'cloudfront.json').get('DistributionList', {}).get('Items', []) or []),
                                "route53_zones": [z['Name'] for z in load(G / 'route53-zones.json').get('HostedZones', [])]},
            "entry_points": entry, "dns_records": dns, "regions": regions, "coverage_gaps": meta.get('problems', [])}
    (R / 'topology.json').write_text(json.dumps(topo, indent=1, default=str), encoding='utf-8')
    print(f"topology -> {R / 'topology.json'}")
    for reg in regions:
        print(f"  {reg['region']}: {len(reg['vpcs'])} VPCs, {sum(len(v['subnets']) for v in reg['vpcs'])} subnets ({sum(1 for v in reg['vpcs'] for s in v['subnets'] if s['public'])} public), "
              f"{len(reg['ecs_services'])} ECS services, {len(reg['lambda_functions'])} functions, {len(reg['load_balancers'])} load balancers, {len(reg['allowed_flows'])} wired/allowed flows")
    print(f"  entry points from the internet: {len(entry)}")
    for e in entry[:40]:
        print(f"    {e['kind']:32} {str(e['name'])[:34]:34} {', '.join(e['open_to_internet'])[:90]}")
    print(f"  coverage gaps: {len(topo['coverage_gaps'])}")


if __name__ == '__main__':
    main()

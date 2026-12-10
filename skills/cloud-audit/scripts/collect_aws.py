#!/usr/bin/env python3
"""Read-only AWS evidence collector for the cloud-audit skill.

usage: collect_aws.py --profile acme-prod-ro --out ~/cloud-audit/aws/<account>/<date>
                      [--regions us-east-2,us-east-1] [--skip-detail]

What it does
  1. global calls (IAM, organization, S3 list, CloudFront, Route 53)
  2. a short baseline in every enabled region, to find where things live and
     whether the per-region security services are on
  3. the full regional list in regions the baseline found in use
  4. per-resource detail (bucket settings, ECS services, listeners, policies)

Every call goes through guard(): only describe/list/get metadata operations are
allowed and anything that returns data or secrets is refused. Every response
goes through scrub() before it is written. Failures are recorded, not hidden:
collect-log.json lists each call that errored or was denied, and the report
must carry those as coverage gaps.
"""
import argparse, base64, json, re, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from scrub import scrub  # noqa: E402
from common import config  # noqa: E402

SAFE = re.compile(r'^(describe-|list-|get-|lookup-|batch-get-|generate-credential-report$)')
# operations that match SAFE but return data, secrets or credentials
DENY = re.compile(r'^(get-secret-value|get-parameter|get-parameters.*|get-object.*|get-password-data|'
                  r'get-log-events|get-item|batch-get-item|get-function|get-records|get-query-results|'
                  r'get-console-output|get-console-screenshot|get-template|get-template-summary|'
                  r'get-authorization-token|get-login-password|get-session-token|get-federation-token|'
                  r'get-cluster-credentials|get-file|get-blob|get-export|get-sdk|get-shard-iterator|'
                  r'get-random-password|get-command-invocation|get-document|get-connection|get-connections|'
                  r'get-api-key|get-api-keys|get-download-url-for-layer|get-instance-access-details|'
                  r'get-relational-database-master-user-password|get-key-pair|get-launch-template-data|'
                  r'batch-get-projects)$')
LOG = []


def guard(args):
    if len(args) < 2 or any(str(a).startswith('-') for a in args[:2]):
        return False
    if '--include-values' in args:
        return False
    op = args[1]
    return bool(SAFE.match(op)) and not DENY.match(op)


def aws(args, profile, region=None, timeout=240):
    if not guard(args):
        return {"_blocked": "refused: not a read-only metadata call"}
    exe = shutil.which('aws') or 'aws'
    cmd = [exe] + list(args) + ['--profile', profile, '--output', 'json', '--no-cli-pager']
    if region:
        cmd += ['--region', region]
    t = time.time()
    try:
        p = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"_error": "timeout"}
    if p.returncode != 0:
        return {"_error": p.stderr.strip()[-400:], "_secs": round(time.time() - t, 1)}
    out = p.stdout.strip()
    if not out:
        return {}
    try:
        return json.loads(out)
    except ValueError:
        return {"_error": "non-json output: " + out[:200]}


def save(path, data, call=None, expected_missing=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(scrub(data), indent=1, default=str), encoding='utf-8')
    if isinstance(data, dict) and ('_error' in data or '_blocked' in data) and not expected_missing:
        LOG.append({"file": str(path), "call": call, "problem": data.get('_error') or data.get('_blocked')})


def load(path):
    try:
        d = json.loads(Path(path).read_text(encoding='utf-8'))
        return {} if isinstance(d, dict) and ('_error' in d or '_blocked' in d) else d
    except Exception:
        return {}


def manifest(name):
    rows = []
    for line in (HERE / 'manifests' / name).read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if line and not line.startswith('#') and '|' in line:
            n, c = line.split('|', 1)
            rows.append((n.strip(), c.split()))
    return rows


NOT_CONFIGURED = ('is not subscribed to AWS Security Hub', 'Macie is not enabled', 'ResourceNotFoundException',
                  'NoSuchEntity', 'AWSOrganizationsNotInUseException')


def run_manifest(pool, name, profile, region, outdir):
    def one(row):
        n, args = row
        data = aws(args, profile, region)
        err = data.get('_error', '') if isinstance(data, dict) else ''
        # "this service is not turned on / nothing is set" is an answer, not a collection failure
        if any(m in err for m in NOT_CONFIGURED):
            data = {"_not_configured": err[-200:]}
        save(outdir / f"{n}.json", data, ' '.join(args) + (f" [{region}]" if region else ''))
    list(pool.map(one, manifest(name)))


# "no such thing configured" answers that are findings in their own right, not collection failures
EXPECTED = ('NoSuch', 'NotFound', 'NoSuchWebsiteConfiguration', 'ResourceNotFoundException', 'ServerSideEncryptionConfigurationNotFound',
            'ReplicationConfigurationNotFound', 'NoSuchPublicAccessBlock', 'NoSuchBucketPolicy', 'NoSuchEntity')


def opt(data):
    """Collapse an expected 'not configured' error to None."""
    if isinstance(data, dict) and '_error' in data and any(e in data['_error'] for e in EXPECTED):
        return None
    return data


def credential_report(profile, out):
    for _ in range(8):
        r = aws(['iam', 'generate-credential-report'], profile)
        if r.get('State') == 'COMPLETE' or '_error' in r:
            break
        time.sleep(2)
    r = aws(['iam', 'get-credential-report'], profile)
    if 'Content' in r:
        (out / 'iam-credential-report.csv').write_text(base64.b64decode(r['Content']).decode('utf-8'), encoding='utf-8')
    else:
        LOG.append({"file": "iam-credential-report.csv", "call": "iam get-credential-report", "problem": r.get('_error')})


def s3_detail(pool, profile, g, d):
    def one(b):
        n = b['Name']
        out_path = d / 's3' / f"{n}.json"

        def A(*a):
            res = opt(aws(['s3api', *a, '--bucket', n], profile))
            if isinstance(res, dict) and ('_error' in res or '_blocked' in res):
                LOG.append({"file": str(out_path), "call": f"s3api {' '.join(a)} {n}", "problem": res.get('_error') or res.get('_blocked')})
            return res

        info = {"name": n, "created": b.get('CreationDate'),
                "location": A('get-bucket-location'), "encryption": A('get-bucket-encryption'),
                "policy_status": A('get-bucket-policy-status'), "public_access_block": A('get-public-access-block'),
                "versioning": A('get-bucket-versioning'), "acl": A('get-bucket-acl'),
                "logging": A('get-bucket-logging'), "replication": A('get-bucket-replication'),
                "lifecycle": A('get-bucket-lifecycle-configuration'), "website": A('get-bucket-website')}
        pol = A('get-bucket-policy')
        if pol and 'Policy' in pol:
            try:
                pol = json.loads(pol['Policy'])
            except ValueError:
                pass
        info['policy'] = pol
        save(out_path, info, f"s3api get-bucket-* {n}")
    list(pool.map(one, load(g / 's3-buckets.json').get('Buckets', [])))
    acct = load(g / 'caller.json').get('Account')
    if acct:
        save(g / 's3-account-public-access-block.json',
             opt(aws(['s3control', 'get-public-access-block', '--account-id', acct], profile, 'us-east-1')) or
             {"PublicAccessBlockConfiguration": None}, 's3control get-public-access-block')


def region_detail(pool, profile, r, raw, d):
    A = lambda *a: aws(list(a), profile, r)
    jobs = []
    J = lambda path, fn, call: jobs.append((path, fn, call))

    for c in load(raw / 'ecs-clusters.json').get('clusterArns', []):
        cn = c.split('/')[-1]
        svcs_res = A('ecs', 'list-services', '--cluster', c)
        if isinstance(svcs_res, dict) and ('_error' in svcs_res or '_blocked' in svcs_res):
            LOG.append({"file": str(d / 'ecs' / f"services-{cn}-0.json"), "call": f"ecs list-services {cn}",
                        "problem": svcs_res.get('_error') or svcs_res.get('_blocked')})
            svcs = []
        else:
            svcs = svcs_res.get('serviceArns', [])
        tds = set()
        for i in range(0, len(svcs), 10):
            ds = A('ecs', 'describe-services', '--cluster', c, '--services', *svcs[i:i + 10])
            save(d / 'ecs' / f"services-{cn}-{i // 10}.json", ds, f"ecs describe-services {cn}")
            for s in ds.get('services', []):
                tds.add(s['taskDefinition'])
        save(d / 'ecs' / f"cluster-{cn}.json", A('ecs', 'describe-clusters', '--clusters', c, '--include', 'SETTINGS'), 'ecs describe-clusters')
        for td in tds:
            J(d / 'ecs' / f"taskdef-{td.split('/')[-1].replace(':', '_')}.json",
              lambda td=td: A('ecs', 'describe-task-definition', '--task-definition', td), f"ecs describe-task-definition {td}")
    for lb in load(raw / 'elbv2-lbs.json').get('LoadBalancers', []):
        arn, n = lb['LoadBalancerArn'], lb['LoadBalancerName']
        J(d / 'elb' / f"listeners-{n}.json", lambda arn=arn: A('elbv2', 'describe-listeners', '--load-balancer-arn', arn), f"elbv2 describe-listeners {n}")
        J(d / 'elb' / f"attributes-{n}.json", lambda arn=arn: A('elbv2', 'describe-load-balancer-attributes', '--load-balancer-arn', arn), f"elbv2 attributes {n}")
    for tg in load(raw / 'elbv2-tgs.json').get('TargetGroups', []):
        arn, n = tg['TargetGroupArn'], tg['TargetGroupName']
        J(d / 'elb' / f"targets-{n}.json", lambda arn=arn: A('elbv2', 'describe-target-health', '--target-group-arn', arn), f"elbv2 describe-target-health {n}")
    for f in load(raw / 'lambda-functions.json').get('Functions', []):
        n = f['FunctionName']
        J(d / 'lambda' / f"policy-{n}.json", lambda n=n: opt(A('lambda', 'get-policy', '--function-name', n)) or {"Policy": None}, f"lambda get-policy {n}")
        J(d / 'lambda' / f"urls-{n}.json", lambda n=n: A('lambda', 'list-function-url-configs', '--function-name', n), f"lambda list-function-url-configs {n}")
    for q in load(raw / 'sqs-queues.json').get('QueueUrls', []):
        J(d / 'sqs' / f"{q.split('/')[-1]}.json", lambda q=q: A('sqs', 'get-queue-attributes', '--queue-url', q, '--attribute-names', 'All'), f"sqs get-queue-attributes {q.split('/')[-1]}")
    for t in load(raw / 'sns-topics.json').get('Topics', []):
        arn = t['TopicArn']
        J(d / 'sns' / f"{arn.split(':')[-1]}.json", lambda arn=arn: A('sns', 'get-topic-attributes', '--topic-arn', arn), f"sns get-topic-attributes {arn.split(':')[-1]}")
    for t in load(raw / 'dynamodb-tables.json').get('TableNames', []):
        J(d / 'dynamodb' / f"{t}.json", lambda t=t: A('dynamodb', 'describe-table', '--table-name', t), f"dynamodb describe-table {t}")
        J(d / 'dynamodb' / f"backups-{t}.json", lambda t=t: A('dynamodb', 'describe-continuous-backups', '--table-name', t), f"dynamodb describe-continuous-backups {t}")
    for k in load(raw / 'kms-keys.json').get('Keys', []):
        kid = k['KeyId']

        def kms(kid=kid):
            dk = A('kms', 'describe-key', '--key-id', kid)
            md = dk.get('KeyMetadata', {})
            if md.get('KeyManager') == 'CUSTOMER' and md.get('KeyState') == 'Enabled' and md.get('KeySpec', 'SYMMETRIC_DEFAULT') == 'SYMMETRIC_DEFAULT':
                rot = A('kms', 'get-key-rotation-status', '--key-id', kid)
                if isinstance(rot, dict) and ('_error' in rot or '_blocked' in rot):
                    LOG.append({"file": str(d / 'kms' / f"{kid}.json"), "call": f"kms get-key-rotation-status {kid}",
                                "problem": rot.get('_error') or rot.get('_blocked')})
                dk['Rotation'] = rot
            return dk
        J(d / 'kms' / f"{kid}.json", kms, f"kms describe-key {kid}")
    for det in load(raw / 'guardduty-detectors.json').get('DetectorIds', []):
        J(d / 'guardduty' / f"{det}.json", lambda det=det: A('guardduty', 'get-detector', '--detector-id', det), 'guardduty get-detector')
    for c in load(raw / 'eks-clusters.json').get('clusters', []):
        J(d / 'eks' / f"{c}.json", lambda c=c: A('eks', 'describe-cluster', '--name', c), f"eks describe-cluster {c}")
    for repo in load(raw / 'ecr-repos.json').get('repositories', []):
        n = repo['repositoryName']
        J(d / 'ecr' / f"policy-{n.replace('/', '_')}.json", lambda n=n: opt(A('ecr', 'get-repository-policy', '--repository-name', n)) or {"policyText": None}, f"ecr get-repository-policy {n}")
    for rule in load(raw / 'events-rules.json').get('Rules', []):
        n = rule['Name']
        J(d / 'events' / f"targets-{n}.json", lambda n=n: A('events', 'list-targets-by-rule', '--rule', n), f"events list-targets-by-rule {n}")
    for api in load(raw / 'apigw-rest.json').get('items', []):
        i = api['id']
        J(d / 'apigw' / f"rest-stages-{i}.json", lambda i=i: A('apigateway', 'get-stages', '--rest-api-id', i), f"apigateway get-stages {i}")
        J(d / 'apigw' / f"rest-authorizers-{i}.json", lambda i=i: A('apigateway', 'get-authorizers', '--rest-api-id', i), f"apigateway get-authorizers {i}")
    for api in load(raw / 'apigwv2.json').get('Items', []):
        i = api['ApiId']
        for what in ('stages', 'routes', 'integrations', 'authorizers'):
            J(d / 'apigw' / f"v2-{what}-{i}.json", lambda i=i, what=what: A('apigatewayv2', f'get-{what}', '--api-id', i), f"apigatewayv2 get-{what} {i}")
    doms = [x['DomainName'] for x in load(raw / 'opensearch-domains.json').get('DomainNames', [])]
    if doms:
        def opensearch_all(doms=doms):
            merged = []
            for i in range(0, len(doms), 5):
                res = A('opensearch', 'describe-domains', '--domain-names', *doms[i:i + 5])
                if isinstance(res, dict) and ('_error' in res or '_blocked' in res):
                    return res
                merged.extend(res.get('DomainStatusList', []))
            return {"DomainStatusList": merged}
        J(d / 'opensearch-domains.json', opensearch_all, 'opensearch describe-domains')
    for p in load(raw / 'cognito-pools.json').get('UserPools', []):
        i = p['Id']
        J(d / 'cognito' / f"{i}.json", lambda i=i: A('cognito-idp', 'describe-user-pool', '--user-pool-id', i), f"cognito-idp describe-user-pool {i}")
    for plan in load(raw / 'backup-plans.json').get('BackupPlansList', []):
        i = plan['BackupPlanId']
        J(d / 'backup' / f"plan-{i}.json", lambda i=i: A('backup', 'get-backup-plan', '--backup-plan-id', i), f"backup get-backup-plan {i}")
        J(d / 'backup' / f"selections-{i}.json", lambda i=i: A('backup', 'list-backup-selections', '--backup-plan-id', i), f"backup list-backup-selections {i}")

    list(pool.map(lambda j: save(j[0], j[1](), j[2]), jobs))


def cloudtrail_detail(pool, profile, regions, out):
    """Collect status and selectors for every trail in its HomeRegion, even if that region has no other workloads."""
    jobs, seen = [], set()
    for r in regions:
        for t in load(out / 'raw' / r / 'cloudtrail-trails.json').get('trailList', []):
            hr = t.get('HomeRegion')
            arn, n = t.get('TrailARN'), t.get('Name')
            if hr == r and arn and arn not in seen:
                seen.add(arn)
                d = out / 'detail' / r / 'cloudtrail'
                jobs.append((d / f"status-{n}.json", lambda arn=arn, r=r: aws(['cloudtrail', 'get-trail-status', '--name', arn], profile, r), f"cloudtrail get-trail-status {n} [{r}]"))
                jobs.append((d / f"selectors-{n}.json", lambda arn=arn, r=r: aws(['cloudtrail', 'get-event-selectors', '--trail-name', arn], profile, r), f"cloudtrail get-event-selectors {n} [{r}]"))
    list(pool.map(lambda j: save(j[0], j[1](), j[2]), jobs))


def global_detail(pool, profile, g, d):
    jobs = []
    for z in load(g / 'route53-zones.json').get('HostedZones', []):
        zid = z['Id'].split('/')[-1]
        jobs.append((d / 'route53' / f"{zid}.json", lambda zid=zid: aws(['route53', 'list-resource-record-sets', '--hosted-zone-id', zid], profile), f"route53 records {zid}"))
    for p in load(g / 'org-scps.json').get('Policies', []):
        pid = p['Id']
        jobs.append((d / 'org' / f"scp-{pid}.json", lambda pid=pid: aws(['organizations', 'describe-policy', '--policy-id', pid], profile), f"organizations describe-policy {pid}"))
        jobs.append((d / 'org' / f"scp-targets-{pid}.json", lambda pid=pid: aws(['organizations', 'list-targets-for-policy', '--policy-id', pid], profile), f"organizations list-targets-for-policy {pid}"))
    list(pool.map(lambda j: save(j[0], j[1](), j[2]), jobs))


def region_in_use(raw):
    if load(raw / 'ec2-instances.json').get('Reservations'): return True
    if any(not v.get('IsDefault') for v in load(raw / 'ec2-vpcs.json').get('Vpcs', [])): return True
    for f, k in (('lambda-functions', 'Functions'), ('rds-instances', 'DBInstances'), ('ecs-clusters', 'clusterArns'),
                 ('elbv2-lbs', 'LoadBalancers'), ('dynamodb-tables', 'TableNames'), ('ec2-eips', 'Addresses')):
        if load(raw / f"{f}.json").get(k): return True
    # an ENI in a default VPC means something is running there even if we did not list its service
    return bool(load(raw / 'ec2-enis.json').get('NetworkInterfaces'))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--profile', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--regions', help='comma list: force the full regional pass in these regions')
    ap.add_argument('--skip-detail', action='store_true')
    ap.add_argument('--allow-any-profile', action='store_true',
                    help='permit a profile that is not in the local config and lacks the read-only suffix (the human must have confirmed it is read-only)')
    a = ap.parse_args()
    cfg = config()
    suffix = cfg.get('aws_profile_suffix', '-ro')
    listed = {v.get('profile') for v in cfg.get('accounts', {}).values()}
    if not (a.profile.endswith(suffix) or a.profile in listed or a.allow_any_profile):
        sys.exit(f"refusing profile '{a.profile}': it is not listed in the local config and its name does not end in '{suffix}', "
                 "the naming convention for read-only audit profiles. Pass --allow-any-profile only after the user confirms "
                 "the role is read-only.")
    out = Path(a.out).expanduser()
    g, started = out / 'raw' / 'global', time.strftime('%Y-%m-%dT%H:%M:%S%z')
    who = aws(['sts', 'get-caller-identity'], a.profile, 'us-east-1')
    if '_error' in who:
        sys.exit(f"cannot authenticate with profile {a.profile}: {who['_error']}")
    print(f"account {who['Account']} as {who['Arn']}", flush=True)

    with ThreadPoolExecutor(8) as pool:
        run_manifest(pool, 'aws-global.txt', a.profile, 'us-east-1', g)
        credential_report(a.profile, g)
        reg_res = aws(['ec2', 'describe-regions'], a.profile, 'us-east-1')
        if isinstance(reg_res, dict) and ('_error' in reg_res or '_blocked' in reg_res):
            LOG.append({"file": str(g / 'ec2-regions.json'), "call": "ec2 describe-regions [us-east-1]",
                        "problem": reg_res.get('_error') or reg_res.get('_blocked')})
            regions = []
        else:
            regions = sorted(x['RegionName'] for x in reg_res.get('Regions', []))
        for r in regions:
            run_manifest(pool, 'aws-baseline.txt', a.profile, r, out / 'raw' / r)
        forced = set((a.regions or '').split(',')) - {''}
        active = [r for r in regions if r in forced or region_in_use(out / 'raw' / r)]
        print(f"regions enabled: {len(regions)}; in use: {', '.join(active) or 'none'}", flush=True)
        for r in active:
            run_manifest(pool, 'aws-regional.txt', a.profile, r, out / 'raw' / r)
        if not a.skip_detail:
            s3_detail(pool, a.profile, g, out / 'detail' / 'global')
            global_detail(pool, a.profile, g, out / 'detail' / 'global')
            cloudtrail_detail(pool, a.profile, regions, out)
            for r in active:
                region_detail(pool, a.profile, r, out / 'raw' / r, out / 'detail' / r)

    meta = {"provider": "aws", "account": who['Account'], "identity": who['Arn'], "profile": a.profile,
            "started": started, "finished": time.strftime('%Y-%m-%dT%H:%M:%S%z'),
            "regions_enabled": regions, "regions_in_use": active, "problems": LOG}
    (out / 'collect-log.json').write_text(json.dumps(meta, indent=1), encoding='utf-8')
    print(f"done: {sum(1 for _ in out.rglob('*.json'))} files in {out}; {len(LOG)} calls failed or were denied (see collect-log.json)")


if __name__ == '__main__':
    main()

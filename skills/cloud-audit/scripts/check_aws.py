#!/usr/bin/env python3
"""Baseline AWS checks over a collect_aws.py run directory.

usage: check_aws.py <run-dir>       writes <run-dir>/findings.json

These are the mechanical checks: the ones that are the same in every account
and that a script gets right every time. Each finding is a *candidate*: the
severity here is a starting point that assumes the worst plausible context.
The analyst pass (see SKILL.md) confirms each critical and high against the raw
evidence and adjusts severity for what the resource actually is.

`ref` values are AWS Security Hub control IDs (FSBP / CIS). They are from
memory of the standard; confirm an ID against current AWS documentation before
quoting it to an auditor.
"""
import csv, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import Findings, load, has_data, not_configured, aslist, days_since  # noqa: E402

# check id: (reference, category, why it matters, fix)
C = {
 'root-no-mfa': ('IAM.9', 'identity', 'The root user can do anything in the account, including closing it, and cannot be restricted by policy. Without MFA a leaked or guessed password is a full takeover.', 'Enable MFA on the root user (hardware key preferred), store it with the break-glass procedure, and stop using root for daily work.'),
 'root-access-key': ('IAM.4', 'identity', 'A root access key is a long-lived credential with unrestricted power that MFA does not protect.', 'Delete the root access keys. Use IAM roles for anything that needed them.'),
 'root-recent-use': ('CIS 1.7', 'identity', 'Routine root use means the most powerful credential is exposed to phishing and mistakes, and its activity is hard to attribute.', 'Move the work to an IAM role; keep root for the few tasks that require it and alert on root sign-in.'),
 'user-no-mfa': ('IAM.5', 'identity', 'A console password without MFA is one phish away from an attacker holding that user\'s permissions.', 'Require MFA for every human user, or better, move people to federated sign-in (IAM Identity Center) and remove IAM passwords.'),
 'key-old': ('IAM.3', 'identity', 'Long-lived access keys leak through laptops, repos and CI logs; the older the key the more places it has been.', 'Rotate or remove the key. Prefer roles (instance profiles, OIDC for CI) so there is no static key.'),
 'cred-unused': ('IAM.22', 'identity', 'Credentials nobody uses still work for whoever finds them.', 'Disable, then delete, passwords and keys unused for 45+ days.'),
 'password-policy': ('IAM.7', 'identity', 'Without an account password policy IAM users can set short, reused passwords.', 'Set a policy (14+ characters, reuse prevention) or remove IAM passwords by federating.'),
 'policy-star': ('IAM.1', 'identity', 'A customer-written policy granting every action on every resource makes each attached principal an administrator, usually by accident.', 'Replace with scoped permissions; if admin is intended, attach the AWS-managed AdministratorAccess to a role so it is visible.'),
 'admin-users': ('IAM.2', 'identity', 'IAM users with standing administrator rights are long-lived admin credentials.', 'Move admin to a role assumed with MFA; keep the count small and named.'),
 'trust-anyone': ('IAM', 'identity', 'A role whose trust policy lets any AWS principal assume it can be used from any account in the world.', 'Restrict the trust policy to the specific account, role or service that needs it.'),
 'trust-external': ('IAM', 'identity', 'A role trusted by an account outside the organization gives that third party whatever the role allows. Without an ExternalId a vendor can be tricked into using it for someone else (confused deputy).', 'Confirm the external account is a current vendor, require an ExternalId, and scope the role.'),
 'no-access-analyzer': ('IAM.28', 'identity', 'Access Analyzer reports resources shared outside the account; without it unintended sharing goes unnoticed.', 'Create an account (or organization) analyzer in each region in use.'),
 'no-security-contact': ('Account.1', 'hygiene', 'AWS sends abuse and compromise notices to the security contact; without one they go to the root mailbox.', 'Set the security alternate contact to a monitored distribution list.'),
 'no-cloudtrail': ('CloudTrail.1', 'logging', 'Without a multi-region trail there is no record of who did what beyond 90 days, and none in a place an attacker cannot reach. Incidents cannot be investigated.', 'Create a multi-region (ideally organization) trail to a locked-down bucket in a separate account.'),
 'cloudtrail-weak': ('CloudTrail.4', 'logging', 'A trail without log-file validation, encryption or a CloudWatch destination can be tampered with unnoticed and cannot drive alerts.', 'Turn on log file validation and KMS encryption, and send the trail to CloudWatch Logs or a SIEM.'),
 'no-guardduty': ('GuardDuty.1', 'logging', 'GuardDuty is the built-in detection for credential theft, crypto-mining and known-bad network activity. Off means compromises are found by the bill.', 'Enable GuardDuty in every region (organization-wide with a delegated admin) and route findings to a monitored channel.'),
 'no-config': ('Config.1', 'logging', 'AWS Config records configuration history; without it there is no way to see what changed or to run continuous compliance rules.', 'Enable the recorder for all resource types in regions in use.'),
 'no-securityhub': ('SecurityHub.1', 'logging', 'Security Hub runs these best-practice checks continuously; without it posture is only known when someone audits.', 'Enable Security Hub with the AWS Foundational Security Best Practices standard.'),
 'no-flow-logs': ('EC2.6', 'logging', 'With VPC flow logs off there is no record of network traffic, so exposure and lateral movement cannot be confirmed or ruled out.', 'Enable flow logs (at least REJECT, ideally ALL) on each VPC in use.'),
 'sg-open-admin': ('EC2.13 / EC2.19', 'network', 'A management or database port reachable from the whole internet is scanned and brute-forced continuously; one weak credential or unpatched service is a foothold.', 'Remove the 0.0.0.0/0 rule. Reach hosts through SSM Session Manager or a VPN; restrict databases to the application security group.'),
 'sg-open-all': ('EC2.18', 'network', 'A rule allowing every port from the internet leaves only the host itself between an attacker and every listening service.', 'Replace with rules for the specific ports and sources the service needs.'),
 'sg-open-other': ('EC2.18', 'network', 'Ports other than web open to the internet are sometimes intended (a mail relay, a VPN endpoint, a media service) and sometimes forgotten. Each is attack surface that should be deliberate.', 'Confirm each port is needed from anywhere; restrict to known peers where the protocol allows.'),
 'default-sg-in-use': ('EC2.2', 'network', 'The default security group lets its members talk to each other on every port. Resources sharing it form one flat network, so one compromised host reaches all the others.', 'Give each tier its own security group, then strip all rules from the default group.'),
 'imds-v1': ('EC2.8', 'network', 'IMDSv1 lets a server-side request forgery in any app on the instance read the instance role credentials.', 'Require IMDSv2 (HttpTokens=required) on instances and in launch templates; set the account default.'),
 'public-ami': ('EC2', 'data', 'A public machine image can be launched by anyone and often contains code, configuration and credentials.', 'Make the image private.'),
 'ebs-default-encryption': ('EC2.7', 'data', 'Without the regional default, new volumes and snapshots are created unencrypted unless every creator remembers.', 'Enable EBS encryption by default in each region in use.'),
 'ebs-unencrypted': ('EC2.3', 'data', 'Unencrypted volumes can be snapshotted and shared in clear text.', 'Re-create from an encrypted snapshot at the next maintenance window.'),
 's3-account-bpa': ('S3.1', 'data', 'Account-level Block Public Access is the guardrail that stops any bucket being made public by mistake.', 'Turn on all four account-level settings (after confirming no bucket is meant to be public).'),
 's3-public': ('S3.2 / S3.3', 'data', 'The bucket policy or ACL lets anyone on the internet read or write it.', 'Remove the public statement or grant; serve public content through CloudFront with origin access control instead.'),
 's3-no-versioning': ('S3.14', 'continuity', 'Without versioning an overwrite or delete, accidental or by ransomware, is permanent.', 'Enable versioning (with a lifecycle rule for old versions) on buckets holding data that matters.'),
 's3-no-tls': ('S3.5', 'data', 'Without a policy denying non-TLS requests the bucket accepts plain HTTP.', 'Add a bucket policy statement denying requests where aws:SecureTransport is false.'),
 'rds-public': ('RDS.2', 'network', 'A database with a public address is one security-group mistake from the internet, and is exposed to anyone inside AWS who can route to it.', 'Set PubliclyAccessible to false and reach it through the VPC.'),
 'rds-unencrypted': ('RDS.3', 'data', 'Storage and snapshots are in clear text.', 'Restore from an encrypted snapshot copy.'),
 'rds-no-backup': ('RDS.11', 'continuity', 'With automated backups off there is no point-in-time recovery: a bad deploy or deletion loses the data.', 'Set backup retention to at least 7 days.'),
 'rds-single-az': ('RDS.5', 'continuity', 'A single-AZ database is down for the duration of any availability-zone or host failure, with recovery measured in tens of minutes or more.', 'Enable Multi-AZ for production databases.'),
 'rds-no-deletion-protection': ('RDS.8', 'continuity', 'One mistaken API call or Terraform change deletes the database.', 'Enable deletion protection.'),
 'ddb-no-pitr': ('DynamoDB.2', 'continuity', 'Without point-in-time recovery a bad write or delete cannot be rolled back.', 'Enable PITR on tables that hold state.'),
 'cache-no-failover': ('ElastiCache.3', 'continuity', 'A cache without a replica and automatic failover is a single point of failure for whatever depends on it.', 'Add a replica in a second AZ with automatic failover, or confirm the application fails open.'),
 'kms-no-rotation': ('KMS.4', 'data', 'Without rotation one key protects all data ever encrypted under it.', 'Enable automatic key rotation.'),
 'secret-no-rotation': ('SecretsManager.1', 'identity', 'Secrets that never rotate stay valid for anyone who copied them.', 'Configure rotation where the service supports it.'),
 'env-secrets': ('ECS.8', 'data', 'Secrets passed as plain environment variables are readable by anyone who can describe the task definition or function, and appear in consoles and deployment tooling.', 'Move them to Secrets Manager or Parameter Store and reference them from the task definition or function.'),
 'ecs-privileged': ('ECS.4', 'network', 'A privileged container has root on its host.', 'Remove the privileged flag; grant specific Linux capabilities if needed.'),
 'lambda-public': ('Lambda.1', 'network', 'The function policy lets any AWS principal invoke it.', 'Restrict the policy to the calling service with a SourceArn or SourceAccount condition.'),
 'lambda-url-open': ('Lambda', 'network', 'A function URL with no authentication is a public endpoint; whatever the function does, anyone can trigger.', 'Use AWS_IAM auth, or front it with API Gateway or CloudFront and authenticate there.'),
 'lambda-runtime': ('Lambda.2', 'hygiene', 'Deprecated runtimes stop receiving security patches and eventually cannot be updated.', 'Move to a supported runtime. Confirm against the current AWS runtime deprecation table.'),
 'queue-topic-public': ('SQS / SNS', 'network', 'The resource policy lets any AWS principal send to or read from it.', 'Restrict the principal, or add a SourceArn / SourceAccount condition.'),
 'ecr-no-scan': ('ECR.1', 'hygiene', 'Images are not scanned for known vulnerabilities when pushed.', 'Enable scan on push (or Inspector enhanced scanning).'),
 'elb-http': ('ELB.1', 'network', 'An internet-facing listener serving plain HTTP without redirecting exposes sessions and credentials in transit.', 'Redirect port 80 to HTTPS.'),
 'cert-expiring': ('ACM.1', 'continuity', 'An expired certificate is an outage.', 'Renew it, and prefer ACM-issued certificates that renew themselves.'),
 'no-backup-plan': ('Backup', 'continuity', 'No AWS Backup plan exists, so anything not covered by a service\'s own backups has no scheduled, tested recovery point.', 'Define backup plans by tag for stateful resources and copy recovery points to a second region or account.'),
 'ec2-no-snapshot': ('EC2.28', 'continuity', 'A running instance whose volumes have no recent snapshot cannot be rebuilt with its data if the host or volume is lost.', 'Cover it with a backup plan, or confirm it is stateless and rebuildable from code.'),
 'single-az': ('Reliability', 'continuity', 'Everything running in one availability zone goes down together when that zone has a problem.', 'Spread instances and services across at least two zones.'),
 'no-ssm': ('SSM.1', 'hygiene', 'Instances not managed by Systems Manager cannot be patched or inventoried centrally, and need SSH for access.', 'Install the SSM agent and attach an instance profile with AmazonSSMManagedInstanceCore.'),
 'org-no-scp': ('Organizations', 'hygiene', 'With only the default FullAWSAccess policy the organization places no limits on member accounts (regions, disabling logging, leaving the org).', 'Add baseline service control policies: deny disabling CloudTrail/GuardDuty/Config, deny unused regions, deny leaving the organization.'),
 'no-federation': ('IAM', 'identity', 'People sign in with per-account IAM users rather than one central identity, so joiners, leavers and MFA are managed by hand in every account.', 'Adopt IAM Identity Center backed by the company identity provider.'),
}

ADMIN_PORTS = {22: 'SSH', 3389: 'RDP', 23: 'Telnet', 21: 'FTP', 445: 'SMB', 5900: 'VNC', 2375: 'Docker', 2379: 'etcd',
               6443: 'Kubernetes API', 10250: 'kubelet'}
DATA_PORTS = {3306: 'MySQL', 5432: 'PostgreSQL', 1433: 'SQL Server', 1521: 'Oracle', 27017: 'MongoDB', 6379: 'Redis',
              11211: 'Memcached', 9200: 'Elasticsearch', 5601: 'Kibana', 9042: 'Cassandra', 5984: 'CouchDB',
              9092: 'Kafka', 2049: 'NFS', 8123: 'ClickHouse', 9000: 'ClickHouse native'}
WEB = {80, 443}
OLD_RUNTIMES = ('python2', 'python3.6', 'python3.7', 'python3.8', 'nodejs4', 'nodejs6', 'nodejs8', 'nodejs10', 'nodejs12',
                'nodejs14', 'nodejs16', 'dotnetcore', 'dotnet5', 'dotnet6', 'ruby2', 'go1.x', 'java8')


def star(doc):
    """True when a policy document allows every action on every resource without a condition."""
    for st in aslist((doc or {}).get('Statement')):
        if st.get('Effect') == 'Allow' and '*' in aslist(st.get('Action')) and '*' in aslist(st.get('Resource')) and not st.get('Condition'):
            return True
    return False


def public_statements(doc):
    out = []
    if isinstance(doc, str):
        try:
            doc = json.loads(doc)
        except ValueError:
            return out
    for st in aslist((doc or {}).get('Statement')):
        p = st.get('Principal')
        anyone = p == '*' or (isinstance(p, dict) and '*' in aslist(p.get('AWS')))
        if st.get('Effect') == 'Allow' and anyone and not st.get('Condition'):
            out.append(st)
    return out


def iam_checks(F, G, acct, org_accounts):
    summ = load(G / 'iam-summary.json').get('SummaryMap', {})
    f = G / 'iam-summary.json'
    if summ and not summ.get('AccountMFAEnabled'):
        F.add('root-no-mfa', 'critical', 'Root user has no MFA', 'root', 'AccountMFAEnabled = 0', f)
    if summ.get('AccountAccessKeysPresent'):
        F.add('root-access-key', 'critical', 'Root user has access keys', 'root', 'AccountAccessKeysPresent = 1', f)

    auth = load(G / 'iam-auth-details.json')
    group_admin = {g['GroupName'] for g in auth.get('GroupDetailList', [])
                   if any(p['PolicyName'] == 'AdministratorAccess' for p in g.get('AttachedManagedPolicies', []))
                   or any(star(p.get('PolicyDocument')) for p in g.get('GroupPolicyList', []))}
    star_policies = {p['PolicyName'] for p in auth.get('Policies', []) if p.get('AttachmentCount')
                     and any(v.get('IsDefaultVersion') and star(v.get('Document')) for v in p.get('PolicyVersionList', []))}
    admins = set()
    for u in auth.get('UserDetailList', []):
        names = {p['PolicyName'] for p in u.get('AttachedManagedPolicies', [])}
        if 'AdministratorAccess' in names or names & star_policies or set(u.get('GroupList', [])) & group_admin \
                or any(star(p.get('PolicyDocument')) for p in u.get('UserPolicyList', [])):
            admins.add(u['UserName'])
    fa = G / 'iam-auth-details.json'
    for p in sorted(star_policies):
        if p != 'AdministratorAccess':
            F.add('policy-star', 'high', f'Customer policy "{p}" grants full administrator access', p, 'Allow Action * on Resource *, attached to at least one principal', fa)
    if admins:
        F.add('admin-users', 'medium', f'{len(admins)} IAM user(s) have standing administrator access', 'iam-users',
              'Users: ' + ', '.join(sorted(admins)), fa)

    rep = G / 'iam-credential-report.csv'
    rows = list(csv.DictReader(rep.open(encoding='utf-8'))) if rep.exists() else []
    no_mfa, old_keys, stale = [], [], []
    for r in rows:
        u = r['user']
        if u == '<root_account>':
            used = [days_since(r.get(k)) for k in ('password_last_used', 'access_key_1_last_used_date', 'access_key_2_last_used_date')]
            used = [d for d in used if d is not None]
            if used and min(used) <= 90:
                F.add('root-recent-use', 'medium', f'Root user was used {min(used)} day(s) ago', 'root', 'from the IAM credential report', rep)
            continue
        if r.get('password_enabled') == 'true':
            if r.get('mfa_active') != 'true':
                no_mfa.append(u)
            d = days_since(r.get('password_last_used'))
            if (d is not None and d > 45) or (r.get('password_last_used') in ('no_information', 'N/A') and (days_since(r.get('user_creation_time')) or 0) > 45):
                stale.append(f"{u} (password unused {d if d is not None else 'ever'}d)")
        for k in ('1', '2'):
            if r.get(f'access_key_{k}_active') == 'true':
                age = days_since(r.get(f'access_key_{k}_last_rotated'))
                used = days_since(r.get(f'access_key_{k}_last_used_date'))
                if age is not None and age > 90:
                    old_keys.append((age, u, k))
                if (used is None and (age or 0) > 45) or (used is not None and used > 45):
                    stale.append(f"{u} (key {k} unused {'ever' if used is None else str(used) + 'd'})")
    admin_no_mfa = [u for u in no_mfa if u in admins]
    if admin_no_mfa:
        F.add('user-no-mfa', 'critical', f'{len(admin_no_mfa)} administrator user(s) can sign in to the console without MFA',
              'iam-admins', 'Users: ' + ', '.join(admin_no_mfa), rep)
    others = [u for u in no_mfa if u not in admins]
    if others:
        F.add('user-no-mfa', 'high', f'{len(others)} IAM user(s) can sign in to the console without MFA', 'iam-users',
              'Users: ' + ', '.join(others), rep)
    if old_keys:
        worst = max(a for a, _, _ in old_keys)
        F.add('key-old', 'high' if worst > 365 else 'medium', f'{len(old_keys)} active access key(s) older than 90 days (oldest {worst} days)',
              'iam-access-keys', '; '.join(f"{u} key {k}: {a}d" for a, u, k in sorted(old_keys, reverse=True)), rep,
              extra={"note": "Keys belonging to administrator users: " + (', '.join(sorted({u for _, u, _ in old_keys if u in admins})) or 'none')})
    if stale:
        F.add('cred-unused', 'medium', f'{len(stale)} credential(s) unused for more than 45 days', 'iam-credentials', '; '.join(stale), rep)

    if not_configured(G / 'iam-password-policy.json') and any(r.get('password_enabled') == 'true' for r in rows if r['user'] != '<root_account>'):
        F.add('password-policy', 'medium', 'No account password policy is set', 'account', 'get-account-password-policy returned NoSuchEntity', G / 'iam-password-policy.json')

    for role in auth.get('RoleDetailList', []):
        if role.get('Path', '').startswith('/aws-service-role/'):
            continue
        for st in aslist((role.get('AssumeRolePolicyDocument') or {}).get('Statement')):
            if st.get('Effect') != 'Allow' or not isinstance(st.get('Principal'), dict):
                if st.get('Effect') == 'Allow' and st.get('Principal') == '*' and not st.get('Condition'):
                    F.add('trust-anyone', 'critical', f'Role {role["RoleName"]} can be assumed by any AWS principal', role['RoleName'], 'Principal "*" with no condition', fa)
                continue
            for p in aslist(st['Principal'].get('AWS')):
                if p == '*' and not st.get('Condition'):
                    F.add('trust-anyone', 'critical', f'Role {role["RoleName"]} can be assumed by any AWS principal', role['RoleName'], 'Principal AWS "*" with no condition', fa)
                else:
                    ext = p.split(':')[4] if p.startswith('arn:') else (p if p.isdigit() else None)
                    if ext and ext != acct:
                        in_org = ext in org_accounts
                        has_ext = 'sts:ExternalId' in json.dumps(st.get('Condition', {}))
                        is_admin = any(x['PolicyName'] == 'AdministratorAccess' for x in role.get('AttachedManagedPolicies', []))
                        sev = 'info' if in_org and not is_admin else ('high' if is_admin and not in_org else 'medium')
                        F.add('trust-external', sev, f'Role {role["RoleName"]} is assumable from account {ext}' + (' (same organization)' if in_org else ' (outside the organization, or organization membership unknown)'),
                              f"{role['RoleName']}<-{ext}", f"principal {p}; ExternalId condition: {'yes' if has_ext else 'no'}; AdministratorAccess: {'yes' if is_admin else 'no'}", fa)

    saml = load(G / 'iam-saml.json').get('SAMLProviderList', [])
    sso = load(G / 'sso-instances.json').get('Instances', [])
    humans = [r for r in rows if r['user'] != '<root_account>' and r.get('password_enabled') == 'true']
    if humans and not saml and not sso:
        F.add('no-federation', 'medium', f'{len(humans)} people sign in with IAM users; no single sign-on is configured', 'account',
              'No SAML providers and no IAM Identity Center instance visible from this account', G / 'iam-saml.json')
    if not_configured(G / 'account-contact-security.json'):
        F.add('no-security-contact', 'low', 'No security alternate contact is set', 'account', 'get-alternate-contact returned ResourceNotFound', G / 'account-contact-security.json')

    scps = load(G / 'org-scps.json').get('Policies')
    if scps is not None and all(p.get('AwsManaged') for p in scps):
        F.add('org-no-scp', 'medium', 'The organization has no service control policies beyond the default', 'organization',
              'Only FullAWSAccess exists', G / 'org-scps.json')


def logging_checks(F, R, regions, active):
    trails, seen = [], set()
    for r in regions:
        for t in load(R / 'raw' / r / 'cloudtrail-trails.json').get('trailList', []):
            if t['TrailARN'] not in seen:
                seen.add(t['TrailARN']); trails.append(t)
    good = []
    for t in trails:
        st = load(R / 'detail' / t.get('HomeRegion', '') / 'cloudtrail' / f"status-{t['Name']}.json")
        if t.get('IsMultiRegionTrail') and st.get('IsLogging'):
            good.append(t)
    home = active[0] if active else 'us-east-1'
    if not good:
        F.add('no-cloudtrail', 'high', 'No multi-region CloudTrail trail is logging', 'account',
              f"{len(trails)} trail(s) found; none is both multi-region and logging. (An organization trail is only visible here if it was created to appear in member accounts.)",
              R / 'raw' / home / 'cloudtrail-trails.json')
    for t in good:
        weak = [n for n, ok in (('log file validation off', t.get('LogFileValidationEnabled')), ('not KMS-encrypted', t.get('KmsKeyId')),
                                ('not sent to CloudWatch Logs', t.get('CloudWatchLogsLogGroupArn'))) if not ok]
        if weak:
            F.add('cloudtrail-weak', 'low', f'Trail {t["Name"]}: ' + ', '.join(weak), t['Name'], ', '.join(weak), R / 'raw' / t['HomeRegion'] / 'cloudtrail-trails.json', t['HomeRegion'])

    def off_in(file, key):
        return [r for r in regions if has_data(R / 'raw' / r / file) and not load(R / 'raw' / r / file).get(key)]
    gd = off_in('guardduty-detectors.json', 'DetectorIds')
    if gd:
        hit = [r for r in gd if r in active]
        F.add('no-guardduty', 'high' if hit else 'medium', f'GuardDuty is off in {len(gd)} of {len(regions)} regions' + (f' including in-use region(s) {", ".join(hit)}' if hit else ' (none of them in use)'),
              'guardduty', 'Off in: ' + ', '.join(gd), R / 'raw' / (hit[0] if hit else gd[0]) / 'guardduty-detectors.json')
    cfg = [r for r in active if has_data(R / 'raw' / r / 'config-recorder-status.json')
           and not any(s.get('recording') for s in load(R / 'raw' / r / 'config-recorder-status.json').get('ConfigurationRecordersStatus', []))]
    if cfg:
        F.add('no-config', 'medium', f'AWS Config is not recording in in-use region(s) {", ".join(cfg)}', 'config', 'No active configuration recorder', R / 'raw' / cfg[0] / 'config-recorder-status.json')
    sh = [r for r in active if (has_data(R / 'raw' / r / 'securityhub.json') or not_configured(R / 'raw' / r / 'securityhub.json'))
          and not load(R / 'raw' / r / 'securityhub.json').get('HubArn')]
    if sh:
        F.add('no-securityhub', 'medium', f'Security Hub is not enabled in in-use region(s) {", ".join(sh)}', 'securityhub', 'describe-hub: account is not subscribed', R / 'raw' / sh[0] / 'securityhub.json')
    aa_checked = [r for r in regions if has_data(R / 'raw' / r / 'access-analyzers.json')]
    if aa_checked and not any(load(R / 'raw' / r / 'access-analyzers.json').get('analyzers') for r in aa_checked):
        F.add('no-access-analyzer', 'low', 'IAM Access Analyzer is not enabled in any region', 'access-analyzer', 'list-analyzers is empty everywhere', R / 'raw' / home / 'access-analyzers.json')


def port_names(perm):
    """Classify one ingress permission: returns (kind, label) where kind is all|admin|data|other|web."""
    proto, lo, hi = perm.get('IpProtocol'), perm.get('FromPort'), perm.get('ToPort')
    if proto == '-1' or (proto in ('tcp', 'udp') and lo == 0 and hi == 65535):
        return 'all', 'all ports' + ('' if proto == '-1' else f' ({proto})')
    if lo is None:
        return 'other', f'protocol {proto}'
    label = f"{proto}/{lo}" if lo == hi else f"{proto}/{lo}-{hi}"
    if proto == 'tcp':
        hits = [f"{n} ({p})" for p, n in {**ADMIN_PORTS, **DATA_PORTS}.items() if lo <= p <= hi]
        if any(lo <= p <= hi for p in ADMIN_PORTS):
            return 'admin', ', '.join(hits)
        if hits:
            return 'data', ', '.join(hits)
        if lo == hi and lo in WEB:
            return 'web', label
    return 'other', label


def network_checks(F, R, regions, active):
    for r in regions:
        raw = R / 'raw' / r
        enis = load(raw / 'ec2-enis.json').get('NetworkInterfaces', [])
        by_sg, public_sg = {}, set()
        for e in enis:
            pub = bool((e.get('Association') or {}).get('PublicIp')) or any((p.get('Association') or {}).get('PublicIp') for p in e.get('PrivateIpAddresses', []))
            for g in e.get('Groups', []):
                by_sg.setdefault(g['GroupId'], []).append(e)
                if pub:
                    public_sg.add(g['GroupId'])
        for sg in load(raw / 'ec2-sgs.json').get('SecurityGroups', []):
            gid, name = sg['GroupId'], sg.get('GroupName')
            kinds = {}
            for perm in sg.get('IpPermissions', []):
                world = any(x.get('CidrIp') == '0.0.0.0/0' for x in perm.get('IpRanges', [])) or any(x.get('CidrIpv6') == '::/0' for x in perm.get('Ipv6Ranges', []))
                if world:
                    k, label = port_names(perm)
                    kinds.setdefault(k, []).append(label)
            att = by_sg.get(gid, [])
            where = (f"attached to {len(att)} network interface(s), " + ("at least one with a public address" if gid in public_sg else "none with a public address")) if att else "not attached to anything"
            users = sorted({(e.get('Attachment') or {}).get('InstanceId') or e.get('InterfaceType', '') + ':' + (e.get('Description') or '')[:40] for e in att})[:8]
            ctx = f"{where}. In use by: {', '.join(users) or 'nothing'}"
            sev_exposed = 'critical' if gid in public_sg else ('medium' if att else 'low')
            if 'all' in kinds:
                F.add('sg-open-all', sev_exposed, f'Security group {name} ({gid}) allows the internet on all ports', gid, f"0.0.0.0/0 -> {', '.join(kinds['all'])}. {ctx}", raw / 'ec2-sgs.json', r)
            if 'admin' in kinds or 'data' in kinds:
                labels = kinds.get('admin', []) + kinds.get('data', [])
                F.add('sg-open-admin', sev_exposed, f'Security group {name} ({gid}) allows the internet to reach {", ".join(labels)}', gid, f"0.0.0.0/0 -> {', '.join(labels)}. {ctx}", raw / 'ec2-sgs.json', r)
            if 'other' in kinds and att:
                F.add('sg-open-other', 'medium' if gid in public_sg else 'low', f'Security group {name} ({gid}) allows the internet on non-web ports: {", ".join(kinds["other"][:6])}', gid,
                      f"0.0.0.0/0 -> {', '.join(kinds['other'])}. {ctx}", raw / 'ec2-sgs.json', r)
            if name == 'default' and att:
                F.add('default-sg-in-use', 'medium', f'The default security group {gid} is in use by {len(att)} network interface(s)', gid,
                      f"VPC {sg.get('VpcId')}. Members can reach each other on every port. {ctx}", raw / 'ec2-sgs.json', r)
    for r in active:
        raw = R / 'raw' / r
        inst = [i for res in load(raw / 'ec2-instances.json').get('Reservations', []) for i in res.get('Instances', [])]
        running = [i for i in inst if i.get('State', {}).get('Name') == 'running']
        name = lambda i: next((t['Value'] for t in i.get('Tags', []) if t['Key'] == 'Name'), i['InstanceId'])
        v1 = [name(i) for i in running if (i.get('MetadataOptions') or {}).get('HttpTokens') != 'required']
        if v1:
            F.add('imds-v1', 'medium', f'{len(v1)} of {len(running)} running instances still allow IMDSv1', 'ec2-instances', ', '.join(v1), raw / 'ec2-instances.json', r)
        managed = {x['InstanceId'] for x in load(raw / 'ssm-managed-instances.json').get('InstanceInformationList', [])}
        unmanaged = [name(i) for i in running if i['InstanceId'] not in managed]
        if unmanaged:
            F.add('no-ssm', 'low', f'{len(unmanaged)} of {len(running)} running instances are not managed by Systems Manager', 'ec2-instances', ', '.join(unmanaged), raw / 'ssm-managed-instances.json', r)
        azs = {}
        for i in running:
            azs.setdefault(i['Placement']['AvailabilityZone'], []).append(name(i))
        if len(running) >= 2 and len(azs) == 1:
            F.add('single-az', 'medium', f'All {len(running)} running instances are in one availability zone ({next(iter(azs))})', 'ec2-instances', ', '.join(next(iter(azs.values()))), raw / 'ec2-instances.json', r)
        vpcs_used = {i.get('VpcId') for i in inst} | {e.get('VpcId') for e in load(raw / 'ec2-enis.json').get('NetworkInterfaces', [])}
        logged = {f['ResourceId'] for f in load(raw / 'ec2-flowlogs.json').get('FlowLogs', [])}
        nolog = sorted(v for v in vpcs_used if v and v not in logged)
        if nolog:
            F.add('no-flow-logs', 'medium', f'{len(nolog)} VPC(s) in use have no flow logs', 'vpc-flow-logs', ', '.join(nolog), raw / 'ec2-flowlogs.json', r)
        pub = [a.get('ImageId') for a in load(raw / 'ec2-amis.json').get('Images', []) if a.get('Public')]
        if pub:
            F.add('public-ami', 'high', f'{len(pub)} machine image(s) are public', 'ec2-amis', ', '.join(pub), raw / 'ec2-amis.json', r)
        for f in sorted((R / 'detail' / r / 'elb').glob('listeners-*.json')):
            lbname = f.stem[len('listeners-'):]
            lb = next((x for x in load(raw / 'elbv2-lbs.json').get('LoadBalancers', []) if x['LoadBalancerName'] == lbname), {})
            for li in load(f).get('Listeners', []):
                if lb.get('Scheme') == 'internet-facing' and li.get('Protocol') == 'HTTP' and not any(a.get('Type') == 'redirect' for a in li.get('DefaultActions', [])):
                    F.add('elb-http', 'low', f'Internet-facing load balancer {lbname} serves plain HTTP on port {li.get("Port")} without redirecting', lbname, 'default action is not a redirect', f, r)


def data_checks(F, R, G, active):
    acct_bpa_path = G / 's3-account-public-access-block.json'
    acct_bpa = (load(acct_bpa_path) or {}).get('PublicAccessBlockConfiguration') or {}
    blocked_by_account = bool(acct_bpa) and all(acct_bpa.get(k) for k in ('BlockPublicAcls', 'IgnorePublicAcls', 'BlockPublicPolicy', 'RestrictPublicBuckets'))
    if has_data(acct_bpa_path) and not blocked_by_account:
        F.add('s3-account-bpa', 'medium', 'Account-level S3 Block Public Access is not fully on', 's3-account', f'settings: {acct_bpa or "none set"}', acct_bpa_path)
    nover, notls = [], []
    for f in sorted((R / 'detail' / 'global' / 's3').glob('*.json')):
        b = load(f)
        if not b:
            continue
        n = b['name']
        bpa = ((b.get('public_access_block') or {}).get('PublicAccessBlockConfiguration')) or {}
        shielded = blocked_by_account or (bpa.get('IgnorePublicAcls') and bpa.get('RestrictPublicBuckets'))
        pol_public = ((b.get('policy_status') or {}).get('PolicyStatus') or {}).get('IsPublic')
        acl_public = [g.get('Permission') for g in (b.get('acl') or {}).get('Grants', []) if 'AllUsers' in (g.get('Grantee') or {}).get('URI', '') or 'AuthenticatedUsers' in (g.get('Grantee') or {}).get('URI', '')]
        if pol_public or acl_public:
            F.add('s3-public', 'medium' if shielded else 'critical', f'Bucket {n} is public' + (' on paper (Block Public Access currently overrides it)' if shielded else ''), n,
                  f"policy public: {bool(pol_public)}; public ACL grants: {acl_public or 'none'}; bucket BPA: {bpa or 'none'}", f)
        ver = b.get('versioning')
        if not (isinstance(ver, dict) and ('_error' in ver or '_blocked' in ver)):
            if ((ver or {}).get('Status')) != 'Enabled':
                nover.append(n)
        pol = b.get('policy')
        if not (isinstance(pol, dict) and ('_error' in pol or '_blocked' in pol)):
            if 'aws:SecureTransport' not in json.dumps(pol if isinstance(pol, dict) else {}):
                notls.append(n)
    if nover:
        F.add('s3-no-versioning', 'low', f'{len(nover)} bucket(s) have versioning off', 's3-buckets', ', '.join(nover), R / 'detail' / 'global' / 's3')
    if notls:
        F.add('s3-no-tls', 'low', f'{len(notls)} bucket(s) do not enforce TLS in their policy', 's3-buckets', ', '.join(notls), R / 'detail' / 'global' / 's3')

    for r in active:
        raw, det = R / 'raw' / r, R / 'detail' / r
        if has_data(raw / 'ec2-ebs-default-encryption.json') and not load(raw / 'ec2-ebs-default-encryption.json').get('EbsEncryptionByDefault'):
            F.add('ebs-default-encryption', 'medium', f'EBS encryption by default is off in {r}', 'ebs-default', 'EbsEncryptionByDefault = false', raw / 'ec2-ebs-default-encryption.json', r)
        vols = load(raw / 'ec2-volumes.json').get('Volumes', [])
        unenc = [v['VolumeId'] for v in vols if not v.get('Encrypted')]
        if unenc:
            F.add('ebs-unencrypted', 'low', f'{len(unenc)} of {len(vols)} EBS volumes are unencrypted', 'ebs-volumes', ', '.join(unenc[:30]), raw / 'ec2-volumes.json', r)
        for db in load(raw / 'rds-instances.json').get('DBInstances', []):
            n, f = db['DBInstanceIdentifier'], raw / 'rds-instances.json'
            if db.get('PubliclyAccessible'):
                F.add('rds-public', 'high', f'Database {n} is publicly accessible', n, f"engine {db.get('Engine')}; security groups {[g['VpcSecurityGroupId'] for g in db.get('VpcSecurityGroups', [])]}", f, r)
            if not db.get('StorageEncrypted'):
                F.add('rds-unencrypted', 'medium', f'Database {n} storage is not encrypted', n, f"engine {db.get('Engine')}", f, r)
            if not db.get('DBClusterIdentifier'):
                if db.get('BackupRetentionPeriod', 0) == 0:
                    F.add('rds-no-backup', 'high', f'Database {n} has automated backups off', n, 'BackupRetentionPeriod = 0', f, r)
                if not db.get('MultiAZ'):
                    F.add('rds-single-az', 'medium', f'Database {n} runs in a single availability zone', n, f"AZ {db.get('AvailabilityZone')}", f, r)
            if not db.get('DeletionProtection') and not db.get('DBClusterIdentifier'):
                F.add('rds-no-deletion-protection', 'low', f'Database {n} has deletion protection off', n, 'DeletionProtection = false', f, r)
        for c in load(raw / 'rds-clusters.json').get('DBClusters', []):
            n, f = c['DBClusterIdentifier'], raw / 'rds-clusters.json'
            if not c.get('StorageEncrypted'):
                F.add('rds-unencrypted', 'medium', f'Database cluster {n} storage is not encrypted', n, f"engine {c.get('Engine')}", f, r)
            if len(c.get('DBClusterMembers', [])) < 2 and not c.get('MultiAZ'):
                F.add('rds-single-az', 'medium', f'Database cluster {n} has a single instance', n, f"{len(c.get('DBClusterMembers', []))} member(s)", f, r)
            if not c.get('DeletionProtection'):
                F.add('rds-no-deletion-protection', 'low', f'Database cluster {n} has deletion protection off', n, 'DeletionProtection = false', f, r)
        nopitr = []
        for f in sorted((det / 'dynamodb').glob('backups-*.json')):
            st = load(f).get('ContinuousBackupsDescription', {}).get('PointInTimeRecoveryDescription', {}).get('PointInTimeRecoveryStatus')
            if st != 'ENABLED':
                nopitr.append(f.stem[len('backups-'):])
        if nopitr:
            F.add('ddb-no-pitr', 'medium', f'{len(nopitr)} DynamoDB table(s) have point-in-time recovery off', 'dynamodb-tables', ', '.join(nopitr), det / 'dynamodb', r)
        for g in load(raw / 'elasticache-repl.json').get('ReplicationGroups', []):
            if g.get('AutomaticFailover') != 'enabled':
                F.add('cache-no-failover', 'medium', f'Cache {g["ReplicationGroupId"]} has no automatic failover', g['ReplicationGroupId'], f"AutomaticFailover = {g.get('AutomaticFailover')}; nodes {len(g.get('MemberClusters', []))}", raw / 'elasticache-repl.json', r)
        norot = []
        for f in sorted((det / 'kms').glob('*.json')):
            k = load(f)
            rot = k.get('Rotation')
            if isinstance(rot, dict) and '_error' not in rot and '_blocked' not in rot and not rot.get('KeyRotationEnabled'):
                norot.append(k['KeyMetadata'].get('Description') or k['KeyMetadata']['KeyId'])
        if norot:
            F.add('kms-no-rotation', 'low', f'{len(norot)} customer-managed KMS key(s) have rotation off', 'kms-keys', ', '.join(norot), det / 'kms', r)
        secrets = load(raw / 'secrets.json').get('SecretList', [])
        nr = [s['Name'] for s in secrets if not s.get('RotationEnabled')]
        if nr:
            F.add('secret-no-rotation', 'low', f'{len(nr)} of {len(secrets)} Secrets Manager secrets have no rotation', 'secrets', ', '.join(nr[:40]), raw / 'secrets.json', r)

        envhits, priv = {}, []
        import re
        sens = re.compile(r'(pass(word)?|secret|token|api[_-]?key|private[_-]?key|credential|conn(ection)?[_-]?str)', re.I)
        for f in sorted((det / 'ecs').glob('taskdef-*.json')):
            td = load(f).get('taskDefinition', {})
            for c in td.get('containerDefinitions', []):
                names = [e.get('name') for e in c.get('environment', []) if sens.search(e.get('name') or '')]
                if names:
                    envhits[f"{td.get('family')}/{c.get('name')}"] = names
                if c.get('privileged'):
                    priv.append(f"{td.get('family')}/{c.get('name')}")
        fns = load(raw / 'lambda-functions.json').get('Functions', [])
        for fn in fns:
            names = [k for k in ((fn.get('Environment') or {}).get('Variables') or {}) if sens.search(k)]
            if names:
                envhits[f"lambda:{fn['FunctionName']}"] = names
        if envhits:
            F.add('env-secrets', 'medium', f'{len(envhits)} task definition container(s) / function(s) hold secret-looking values in plain environment variables', 'env-secrets',
                  '; '.join(f"{k}: {', '.join(v)}" for k, v in envhits.items()), det / 'ecs', r,
                  extra={"note": "Variable names only; values were redacted at collection."})
        if priv:
            F.add('ecs-privileged', 'medium', f'{len(priv)} container(s) run privileged', 'ecs-privileged', ', '.join(priv), det / 'ecs', r)
        old = [f"{fn['FunctionName']} ({fn.get('Runtime')})" for fn in fns if (fn.get('Runtime') or '').startswith(OLD_RUNTIMES)]
        if old:
            F.add('lambda-runtime', 'medium', f'{len(old)} Lambda function(s) use a deprecated runtime', 'lambda-runtimes', ', '.join(old), raw / 'lambda-functions.json', r)
        for f in sorted((det / 'lambda').glob('policy-*.json')):
            if public_statements(load(f).get('Policy')):
                n = f.stem[len('policy-'):]
                F.add('lambda-public', 'high', f'Lambda function {n} can be invoked by any AWS principal', n, 'policy statement with Principal "*" and no condition', f, r)
        for f in sorted((det / 'lambda').glob('urls-*.json')):
            for u in load(f).get('FunctionUrlConfigs', []):
                if u.get('AuthType') == 'NONE':
                    n = f.stem[len('urls-'):]
                    F.add('lambda-url-open', 'medium', f'Lambda function {n} has a public URL with no authentication', n, 'AuthType NONE', f, r)
        for kind, attr in (('sqs', 'Policy'), ('sns', 'Policy')):
            for f in sorted((det / kind).glob('*.json')):
                if public_statements((load(f).get('Attributes') or {}).get(attr)):
                    F.add('queue-topic-public', 'high', f'{kind.upper()} resource {f.stem} accepts any AWS principal', f.stem, 'policy statement with Principal "*" and no condition', f, r)
        repos = load(raw / 'ecr-repos.json').get('repositories', [])
        noscan = [x['repositoryName'] for x in repos if not (x.get('imageScanningConfiguration') or {}).get('scanOnPush')]
        if noscan and (load(raw / 'inspector.json').get('accounts') or [{}])[0].get('resourceState', {}).get('ecr', {}).get('status') != 'ENABLED':
            F.add('ecr-no-scan', 'low', f'{len(noscan)} of {len(repos)} container repositories are not scanned on push', 'ecr-repos', ', '.join(noscan), raw / 'ecr-repos.json', r)
        for c in load(raw / 'acm.json').get('CertificateSummaryList', []):
            left = days_since(str(c.get('NotAfter', '')))
            if left is not None and c.get('InUse') and -left < 30:
                F.add('cert-expiring', 'high' if -left < 7 else 'medium', f'Certificate for {c.get("DomainName")} expires in {-left} day(s)', c.get('DomainName'), f"NotAfter {c.get('NotAfter')}", raw / 'acm.json', r)

        plans = load(raw / 'backup-plans.json').get('BackupPlansList', [])
        if has_data(raw / 'backup-plans.json') and not plans:
            F.add('no-backup-plan', 'medium', f'No AWS Backup plan exists in {r}', 'aws-backup', 'list-backup-plans is empty', raw / 'backup-plans.json', r)
        newest = {}
        for s in load(raw / 'ec2-snapshots.json').get('Snapshots', []):
            d = days_since(str(s.get('StartTime', '')))
            if d is not None:
                newest[s.get('VolumeId')] = min(d, newest.get(s.get('VolumeId'), 10 ** 6))
        protected = {p['ResourceArn'].split('/')[-1] for p in load(raw / 'backup-protected.json').get('Results', [])}
        bare = []
        for res in load(raw / 'ec2-instances.json').get('Reservations', []):
            for i in res.get('Instances', []):
                if i.get('State', {}).get('Name') != 'running' or i['InstanceId'] in protected:
                    continue
                vids = [m['Ebs']['VolumeId'] for m in i.get('BlockDeviceMappings', []) if 'Ebs' in m]
                if vids and all(newest.get(v, 10 ** 6) > 30 and v not in protected for v in vids):
                    bare.append(next((t['Value'] for t in i.get('Tags', []) if t['Key'] == 'Name'), i['InstanceId']))
        if bare:
            F.add('ec2-no-snapshot', 'medium', f'{len(bare)} running instance(s) have no snapshot or backup in the last 30 days', 'ec2-backups', ', '.join(bare), raw / 'ec2-snapshots.json', r)


def main():
    R = Path(sys.argv[1]).expanduser()
    meta = json.loads((R / 'collect-log.json').read_text(encoding='utf-8'))
    acct, regions, active = meta['account'], meta['regions_enabled'], meta['regions_in_use']
    G = R / 'raw' / 'global'
    org_accounts = {a['Id'] for a in load(G / 'org-accounts.json').get('Accounts', [])}
    F = Findings('aws', acct, C)
    iam_checks(F, G, acct, org_accounts)
    logging_checks(F, R, regions, active)
    network_checks(F, R, regions, active)
    data_checks(F, R, G, active)
    F.write(R / 'findings.json')


if __name__ == '__main__':
    main()

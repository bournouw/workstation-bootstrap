"""Unit and offline fixture tests for cloud-audit scripts (stdlib only)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPTS.parent
AZURE_FIXTURE = SKILL_ROOT / 'evals' / 'reviews-collected-azure-evidence' / 'files' / 'azure-bad-tenant'

sys.path.insert(0, str(SCRIPTS))
import check_aws  # noqa: E402
import check_azure  # noqa: E402
import collect_aws  # noqa: E402
import collect_azure  # noqa: E402
import common  # noqa: E402
import footprint  # noqa: E402
import scan_repos  # noqa: E402
import scrub  # noqa: E402


class TestScrub(unittest.TestCase):
    def test_preserves_metadata_fields_and_imds_http_tokens(self):
        payload = {
            'MetadataOptions': {'HttpTokens': 'required', 'HttpEndpoint': 'enabled'},
            'sasPolicy': {'sasExpirationPeriod': '1.00:00:00', 'expirationAction': 'Log'},
            'tokenUri': 'https://oauth2.googleapis.com/token',
            'KeyMetadata': {'KeySpec': 'SYMMETRIC_DEFAULT'},
        }
        out = scrub.scrub(payload)
        self.assertEqual(out['MetadataOptions']['HttpTokens'], 'required')
        self.assertEqual(out['sasPolicy']['sasExpirationPeriod'], '1.00:00:00')
        self.assertEqual(out['tokenUri'], 'https://oauth2.googleapis.com/token')

    def test_redacts_dict_and_list_containers_and_credentialed_uris(self):
        payload = {
            'environment': [{'name': 'DB_PASS', 'value': 's3cr3t'}],
            'StageVariables': {'DB_HOST': '10.0.0.1', 'API_KEY': 'xyz'},
            'variables': {'FOO': 'bar'},
            'environmentVariables': {'STRIPE': 'sk_live_123'},
            'DATABASE_URL': 'postgres://admin:hunter2@db.internal:5432/app',
            'SAS_URL': 'https://acct.blob.core.windows.net/c?sv=2024&sig=abcdef',
            'sasToken': 'sv=2024&sig=abcdef',
        }
        out = scrub.scrub(payload)
        self.assertTrue(out['environment'][0]['value'].startswith('<redacted'))
        self.assertTrue(out['StageVariables']['DB_HOST'].startswith('<redacted'))
        self.assertTrue(out['variables']['FOO'].startswith('<redacted'))
        self.assertTrue(out['environmentVariables']['STRIPE'].startswith('<redacted'))
        self.assertTrue(out['DATABASE_URL'].startswith('<redacted'))
        self.assertTrue(out['SAS_URL'].startswith('<redacted'))
        self.assertTrue(out['sasToken'].startswith('<redacted'))


class TestCommon(unittest.TestCase):
    def test_days_since_utc_and_placeholders(self):
        now = time.time()
        two_days_ago = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(now - 2 * 86400 - 60))
        self.assertEqual(common.days_since(two_days_ago), 2)
        self.assertEqual(common.days_since(now - 5 * 86400 - 60), 5)
        self.assertIsNone(common.days_since('N/A'))
        self.assertIsNone(common.days_since('no_information'))
        self.assertIsNone(common.days_since(None))

    def test_has_data_distinguishes_errors_and_missing(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            self.assertFalse(common.has_data(p / 'missing.json'))
            (p / 'err.json').write_text(json.dumps({'_error': 'AccessDenied'}), encoding='utf-8')
            self.assertFalse(common.has_data(p / 'err.json'))
            (p / 'blk.json').write_text(json.dumps({'_blocked': 'refused'}), encoding='utf-8')
            self.assertFalse(common.has_data(p / 'blk.json'))
            (p / 'ok.json').write_text(json.dumps([]), encoding='utf-8')
            self.assertTrue(common.has_data(p / 'ok.json'))


class TestGuards(unittest.TestCase):
    def test_aws_manifests_allowed_and_unsafe_blocked(self):
        for name in ('aws-global.txt', 'aws-baseline.txt', 'aws-regional.txt'):
            for _, args in collect_aws.manifest(name):
                self.assertTrue(collect_aws.guard(args), f"unexpectedly blocked: {name} {args}")
        for bad in (
            ['s3api', 'delete-bucket', '--bucket', 'x'],
            ['secretsmanager', 'get-secret-value', '--secret-id', 'x'],
            ['ssm', 'get-command-invocation', '--command-id', 'x'],
            ['glue', 'get-connection', '--name', 'x'],
            ['apigateway', 'get-api-keys', '--include-values'],
            ['--region', 'us-east-1', 'ec2', 'describe-instances'],
            ['ec2'],
        ):
            self.assertFalse(collect_aws.guard(bad), f"should have blocked: {bad}")

    def test_azure_manifests_allowed_and_unsafe_blocked(self):
        for _, args in collect_azure.manifest('azure-subscription.txt'):
            self.assertTrue(collect_azure.guard(args), f"unexpectedly blocked: {args}")
        self.assertTrue(collect_azure.guard(['rest', '--method', 'get', '--url', 'https://graph.microsoft.com/v1.0/domains']))
        for bad in (
            ['rest', '--method'],
            ['rest', '--method', 'get', '--method', 'post', '--url', 'https://graph.microsoft.com/v1.0/users'],
            ['rest', '--method', 'get', '-m', 'delete', '--url', 'https://graph.microsoft.com/v1.0/users'],
            ['rest', '--method', 'get', '--url', 'https://myvault.vault.azure.net/secrets/foo?api-version=7.4'],
            ['keyvault', 'secret', 'show', '--vault-name', 'kv', '--name', 'x'],
            ['storage', 'account', 'keys', 'list', '--account-name', 'sa'],
            ['vm', 'delete', '--name', 'vm1'],
        ):
            self.assertFalse(collect_azure.guard(bad), f"should have blocked: {bad}")


class TestAwsChecks(unittest.TestCase):
    def test_imds_v2_after_scrub_and_empty_inspector_and_idle_home_trail(self):
        with tempfile.TemporaryDirectory() as td:
            run = Path(td)
            (run / 'collect-log.json').write_text(json.dumps({
                'provider': 'aws', 'account': '111111111111',
                'regions_enabled': ['us-east-1', 'us-west-2'],
                'regions_in_use': ['us-west-2'],
                'started': '2026-01-01T00:00:00Z', 'finished': '2026-01-01T00:05:00Z',
                'problems': [],
            }), encoding='utf-8')
            g = run / 'raw' / 'global'
            g.mkdir(parents=True)
            (g / 'iam-summary.json').write_text(json.dumps({'SummaryMap': {'AccountMFAEnabled': 1, 'AccountAccessKeysPresent': 0}}), encoding='utf-8')

            # Multi-region trail homed in idle us-east-1
            r1 = run / 'raw' / 'us-east-1'
            r1.mkdir(parents=True)
            (r1 / 'cloudtrail-trails.json').write_text(json.dumps({
                'trailList': [{'Name': 'org-trail', 'TrailARN': 'arn:aws:cloudtrail:us-east-1:111111111111:trail/org-trail',
                               'HomeRegion': 'us-east-1', 'IsMultiRegionTrail': True,
                               'LogFileValidationEnabled': True, 'KmsKeyId': 'k1', 'CloudWatchLogsLogGroupArn': 'lg1'}]
            }), encoding='utf-8')
            d1 = run / 'detail' / 'us-east-1' / 'cloudtrail'
            d1.mkdir(parents=True)
            (d1 / 'status-org-trail.json').write_text(json.dumps({'IsLogging': True}), encoding='utf-8')

            # Active us-west-2 with IMDSv2 instance (passed through scrub) and empty inspector accounts list
            r2 = run / 'raw' / 'us-west-2'
            r2.mkdir(parents=True)
            inst_payload = scrub.scrub({
                'Reservations': [{'Instances': [{
                    'InstanceId': 'i-123', 'State': {'Name': 'running'}, 'VpcId': 'vpc-1',
                    'Placement': {'AvailabilityZone': 'us-west-2a'},
                    'MetadataOptions': {'HttpTokens': 'required'},
                    'Tags': [{'Key': 'Name', 'Value': 'app-1'}],
                }]}]
            })
            (r2 / 'ec2-instances.json').write_text(json.dumps(inst_payload), encoding='utf-8')
            (r2 / 'ecr-repos.json').write_text(json.dumps({'repositories': [{'repositoryName': 'app', 'imageScanningConfiguration': {'scanOnPush': False}}]}), encoding='utf-8')
            (r2 / 'inspector.json').write_text(json.dumps({'accounts': []}), encoding='utf-8')
            # Denied guardduty file should not trigger no-guardduty
            (r2 / 'guardduty-detectors.json').write_text(json.dumps({'_error': 'AccessDeniedException'}), encoding='utf-8')

            F = common.Findings('aws', '111111111111', check_aws.C)
            check_aws.iam_checks(F, g, '111111111111', set())
            check_aws.logging_checks(F, run, ['us-east-1', 'us-west-2'], ['us-west-2'])
            check_aws.network_checks(F, run, ['us-east-1', 'us-west-2'], ['us-west-2'])
            check_aws.data_checks(F, run, g, ['us-west-2'])
            checks = {f['check'] for f in F.items}
            self.assertNotIn('imds-v1', checks)
            self.assertNotIn('no-cloudtrail', checks)
            self.assertNotIn('no-guardduty', checks)
            self.assertIn('ecr-no-scan', checks)


class TestAzureChecksAndPipeline(unittest.TestCase):
    def test_ca_single_app_policy_does_not_count_as_tenant_wide_mfa(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td) / 'tenant'
            e = t / 'entra'
            e.mkdir(parents=True)
            (e / 'security-defaults.json').write_text(json.dumps({'isEnabled': False}), encoding='utf-8')
            (e / 'ca-policies.json').write_text(json.dumps({'value': [{
                'displayName': 'MFA for one app only',
                'state': 'enabled',
                'conditions': {'users': {'includeUsers': ['All']}, 'applications': {'includeApplications': ['single-app-id']}},
                'grantControls': {'builtInControls': ['mfa']},
            }]}), encoding='utf-8')
            F = common.Findings('azure', 'tenant-1', check_azure.C)
            check_azure.entra_checks(F, t)
            self.assertIn('no-mfa-policy', {f['check'] for f in F.items})

    def test_azure_fixture_pipeline_ranking_and_diff(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            run1 = base / '2026-12-09'
            run2 = base / '2026-12-10'
            shutil.copytree(AZURE_FIXTURE, run1)
            shutil.copytree(AZURE_FIXTURE, run2)

            cfg_path = base / 'config.json'
            cfg_path.write_text(json.dumps({
                'accounts': {
                    '11111111-1111-1111-1111-111111111111': {'name': 'Contoso-Prod', 'env': 'prod', 'provider': 'azure'},
                    '22222222-2222-2222-2222-222222222222': {'name': 'Contoso-Dev', 'env': 'nonprod', 'provider': 'azure'},
                }
            }), encoding='utf-8')
            env = {**os.environ, 'CLOUD_AUDIT_CONFIG': str(cfg_path)}

            for r in (run1, run2):
                for script in ('map_azure.py', 'check_azure.py', 'footprint.py'):
                    res = subprocess.run([sys.executable, str(SCRIPTS / script), str(r)], capture_output=True, text=True, env=env)
                    self.assertEqual(res.returncode, 0, f"{script} failed: {res.stderr}\n{res.stdout}")

            combined_path = base / 'combined.json'
            res = subprocess.run([sys.executable, str(SCRIPTS / 'summarize.py'), str(run2), '--out', str(combined_path)],
                                 capture_output=True, text=True, env=env)
            self.assertEqual(res.returncode, 0, f"summarize.py failed: {res.stderr}\n{res.stdout}")
            combined = json.loads(combined_path.read_text(encoding='utf-8'))

            # Missing diag-subscription.json in Contoso-Dev must not trigger no-activity-log-export
            dev_activity = [f for f in combined['findings'] if f['region'] == 'Contoso-Dev' and f['check'] == 'no-activity-log-export']
            self.assertEqual(dev_activity, [])

            # Prod subscription findings inherit environment='prod' from config keyed by subscription ID
            prod_findings = [f for f in combined['findings'] if f.get('subscription_id') == '11111111-1111-1111-1111-111111111111']
            self.assertTrue(prod_findings)
            self.assertTrue(all(f['environment'] == 'prod' for f in prod_findings))

            # Wide-open SQL server is not double-counted as public-data-endpoint
            sql_dups = [f for f in combined['findings'] if f['check'] == 'public-data-endpoint' and f['resource'] == 'sql-contoso']
            self.assertEqual(sql_dups, [])

            # Identical re-run has zero false "new" findings (including footprint findings)
            self.assertEqual(combined['runs'][0]['new'], [])
            self.assertEqual(combined['runs'][0]['resolved'], [])

    def test_footprint_ports_of_handles_aws_and_azure_labels(self):
        self.assertEqual(footprint.ports_of(['tcp/443', 'RDP (3389)', 'SSH (22), MySQL (3306)']), [22, 443, 3306, 3389])


class TestScanRepos(unittest.TestCase):
    def test_skips_secret_files_extracts_functions_and_correlates_cloud_topology(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            code_root = base / 'code'

            # Repo 1: Python FastAPI ECS service + secret files that must be skipped
            r_orders = code_root / 'orders-api'
            (r_orders / 'routes').mkdir(parents=True)
            (r_orders / '.env').write_text('DB_PASSWORD=supersecret_do_not_read\n', encoding='utf-8')
            (r_orders / 'prod.pem').write_text('-----BEGIN PRIVATE KEY-----\nFAKE\n', encoding='utf-8')
            (r_orders / 'terraform.tfstate').write_text('{"secret": "nope"}', encoding='utf-8')
            (r_orders / '.env.example').write_text('ORDERS_DB_URL=\n', encoding='utf-8')
            (r_orders / 'Dockerfile').write_text('FROM python:3.12\n', encoding='utf-8')
            (r_orders / 'routes' / 'orders.py').write_text(
                'import os, boto3, psycopg2\n'
                'SQS = boto3.client("sqs")\n'
                'DB = os.environ["ORDERS_DB_URL"]\n'
                'STRIPE = "https://api.stripe.com/v1/charges"\n'
                '@app.post("/v1/orders")\n'
                'def create_order():\n'
                '    pass\n',
                encoding='utf-8',
            )
            (r_orders / '.git').mkdir()
            (r_orders / '.git' / 'config').write_text('[remote "origin"]\n\turl = https://user:ghp_secret@github.com/acme/orders-api.git\n', encoding='utf-8')

            # Repo 2: TS Lambda matched by handler path
            r_hook = code_root / 'billing-service'
            (r_hook / 'handlers').mkdir(parents=True)
            (r_hook / 'handlers' / 'webhook.ts').write_text(
                'import { S3Client } from "@aws-sdk/client-s3";\n'
                'const bucket = process.env.EXPORT_BUCKET;\n'
                'export const handler = async (event: any) => {};\n',
                encoding='utf-8',
            )

            # Repo 3: Unmatched repo
            r_orphan = code_root / 'orphan-tool'
            r_orphan.mkdir(parents=True)
            (r_orphan / 'main.py').write_text('print("hi")\n', encoding='utf-8')

            # Synthetic AWS topology.json with 2 matched services + 1 unmatched service
            aws_run = base / 'aws-run'
            aws_run.mkdir()
            (aws_run / 'topology.json').write_text(json.dumps({
                'provider': 'aws', 'account': '111111111111',
                'regions': [{
                    'region': 'us-east-2',
                    'ecs_services': [
                        {'id': 'orders-api', 'cluster': 'prod', 'task_role': 'orders-role',
                         'containers': [{'name': 'api', 'image': '111111111111.dkr.ecr.us-east-2.amazonaws.com/orders-api:latest',
                                         'env_names': ['ORDERS_DB_URL'], 'secret_names': ['STRIPE_KEY']}],
                         'subnets': ['subnet-1'], 'security_groups': ['sg-1'], 'target_groups': ['tg-orders'], 'public_ip': False},
                        {'id': 'legacy-cron', 'cluster': 'prod', 'task_role': 'cron-role',
                         'containers': [{'name': 'cron', 'image': 'legacy-cron:1', 'env_names': [], 'secret_names': []}],
                         'subnets': ['subnet-1'], 'security_groups': ['sg-1'], 'target_groups': [], 'public_ip': False},
                    ],
                    'lambda_functions': [
                        {'id': 'billing-webhook', 'runtime': 'nodejs20.x', 'handler': 'handlers/webhook.handler',
                         'role': 'billing-role', 'vpc': None, 'subnets': [], 'security_groups': [], 'env_names': ['EXPORT_BUCKET']},
                    ],
                }],
            }), encoding='utf-8')

            # Also include Azure fixture run after map_azure.py
            az_run = base / 'az-run'
            shutil.copytree(AZURE_FIXTURE, az_run)
            r_portal = code_root / 'contoso-portal'
            r_portal.mkdir(parents=True)
            (r_portal / 'index.js').write_text('app.get("/health", () => {});\n', encoding='utf-8')
            res_map = subprocess.run([sys.executable, str(SCRIPTS / 'map_azure.py'), str(az_run)], capture_output=True, text=True)
            self.assertEqual(res_map.returncode, 0, res_map.stderr)

            out_path = base / 'repo-map.json'
            res = subprocess.run(
                [sys.executable, str(SCRIPTS / 'scan_repos.py'), '--roots', str(code_root),
                 '--runs', str(aws_run), str(az_run), '--out', str(out_path)],
                capture_output=True, text=True,
            )
            self.assertEqual(res.returncode, 0, f"{res.stderr}\n{res.stdout}")
            raw_text = out_path.read_text(encoding='utf-8')
            self.assertNotIn('supersecret_do_not_read', raw_text)
            self.assertNotIn('ghp_secret', raw_text)

            data = json.loads(raw_text)
            self.assertEqual(data['summary']['repos_scanned'], 4)
            self.assertGreaterEqual(data['summary']['secret_files_skipped'], 3)
            self.assertEqual(data['summary']['matched_services'], 3)
            self.assertEqual([u['name'] for u in data['unmatched_cloud_services']], ['legacy-cron'])
            self.assertEqual([u['name'] for u in data['unmatched_repos']], ['orphan-tool'])

            by_repo = {r['name']: r for r in data['repos']}
            orders = by_repo['orders-api']
            self.assertEqual(orders['remote'], 'https://github.com/acme/orders-api.git')
            self.assertIn('sqs', orders['outbound']['aws_sdk'])
            self.assertIn('postgres', orders['outbound']['datastores'])
            self.assertIn('api.stripe.com', orders['outbound']['external_hosts'])
            self.assertTrue(any(f['name'] == 'POST /v1/orders' and f.get('handler') == 'create_order' for f in orders['functions']))

            by_svc = {c['service']['name']: c for c in data['correlations']}
            self.assertEqual(by_svc['orders-api']['repo'], 'orders-api')
            self.assertEqual(by_svc['billing-webhook']['repo'], 'billing-service')
            self.assertEqual(by_svc['billing-webhook']['confidence'], 'high')
            self.assertEqual(by_svc['contoso-portal']['repo'], 'contoso-portal')


if __name__ == '__main__':
    unittest.main()

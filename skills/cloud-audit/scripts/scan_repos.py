#!/usr/bin/env python3
"""Read-only application repository scanner and cloud-topology correlator.

usage: scan_repos.py [--roots dir1,dir2] [--runs run1 run2 ...] [--out repo-map.json]

Scans repositories listed under `code_roots` (and explicit `repos` mappings) in
the local cloud-audit config (or passed via --roots), extracts deployable
services, functions/routes/handlers, referenced environment variable *names*,
and outbound service/datastore/third-party dependencies, and correlates them
with `topology.json` from one or more audit run directories.

Safety model:
  - Strictly read-only: never modifies repositories or executes repo code.
  - Never reads secret files (.env, *.pem, *.key, *.tfstate, *.tfvars, etc.).
  - Records environment variable NAMES and outbound HOSTNAMES only, never
    secret values or query strings, and passes all output through scrub.py.
"""
import argparse, json, re, sys, time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from common import config, load  # noqa: E402
from scrub import scrub  # noqa: E402

SKIP_DIRS = {
    '.git', '.hg', '.svn', 'node_modules', '.venv', 'venv', 'env', '__pycache__',
    'dist', 'build', 'out', 'target', 'bin', 'obj', '.next', '.nuxt', '.svelte-kit',
    '.terraform', '.terragrunt-cache', 'vendor', '.idea', '.vscode', 'coverage',
    '.pytest_cache', '.mypy_cache', '.ruff_cache', 'cdk.out', '.aws-sam',
}
SECRET_FILE_RE = re.compile(
    r'(^\.env($|\.(?!example$|sample$|template$))|'
    r'\.(pem|key|p12|pfx|jks|keystore|crt|cer|der|tfstate(\.backup)?|tfvars(\.json)?)$|'
    r'(^|[._-])(secrets?|credentials?|kubeconfig|id_rsa|id_ed25519)([._-]|$))',
    re.I,
)
CODE_EXTS = {
    '.py', '.js', '.jsx', '.ts', '.tsx', '.mjs', '.cjs', '.go', '.cs', '.java', '.kt',
    '.rb', '.php', '.rs', '.tf', '.bicep', '.yml', '.yaml', '.json', '.toml',
}
MAX_FILE_BYTES = 512 * 1024
MAX_FILES_PER_REPO = 2500

IGNORE_HOSTS = {
    'localhost', '127.0.0.1', '0.0.0.0', 'example.com', 'example.org', 'example.net',
    'w3.org', 'www.w3.org', 'schemas.microsoft.com', 'schemas.openxmlformats.org',
    'json-schema.org', 'json.schemastore.org', 'github.com', 'raw.githubusercontent.com',
    'registry.npmjs.org', 'pypi.org', 'docs.aws.amazon.com', 'learn.microsoft.com',
    'developer.mozilla.org', 'apache.org', 'www.apache.org', 'opensource.org',
    'spdx.org', 'purl.org', 'xmlns.com', 'tools.ietf.org', 'datatracker.ietf.org',
}
GENERIC_ENVS = {
    'PATH', 'HOME', 'USER', 'PORT', 'HOST', 'NODE_ENV', 'ENV', 'ENVIRONMENT',
    'DEBUG', 'LOG_LEVEL', 'TZ', 'PWD', 'SHELL', 'AWS_REGION', 'AWS_DEFAULT_REGION',
    'AZURE_REGION', 'CI', 'PYTHONPATH',
}

# Patterns for functions, routes, and event handlers: (kind, regex, group_map)
ROUTE_PATTERNS = [
    # Python FastAPI / Flask / Blueprint
    ('http-route', re.compile(r'@\w+\.(get|post|put|delete|patch|options|head|route)\(\s*["\']([^"\']+)["\']'), 'method_path'),
    # Python Django URLs
    ('http-route', re.compile(r'\b(?:re_)?path\(\s*["\']([^"\']*)["\']\s*,\s*([\w.]+)'), 'path_handler'),
    # Python Azure Functions v2 decorators
    ('azure-function', re.compile(r'@\w+\.(route|timer_trigger|service_bus_queue_trigger|service_bus_topic_trigger|queue_trigger|blob_trigger|cosmos_db_trigger|event_hub_message_trigger)\(([^)\n]{0,120})'), 'trigger_args'),
    # Python Celery / background tasks
    ('worker-task', re.compile(r'@(?:\w+\.)?(?:shared_task|task)\b'), 'decorator_next_def'),
    # Python Lambda handlers
    ('lambda-handler', re.compile(r'^\s*def\s+(lambda_handler|handler)\s*\(', re.M), 'func_name'),
    # JS/TS Express / Fastify / Hono / Koa
    ('http-route', re.compile(r'\b(?:app|router|server|fastify|api)\.(get|post|put|delete|patch|all)\(\s*["\'`]([^"\'`]+)["\'`]'), 'method_path'),
    # JS/TS NestJS / Spring / .NET attributes
    ('http-route', re.compile(r'@(Get|Post|Put|Delete|Patch|RequestMapping|GetMapping|PostMapping|PutMapping|DeleteMapping|PatchMapping)\(\s*(?:value\s*=\s*)?["\']([^"\']*)["\']'), 'method_path'),
    ('http-route', re.compile(r'\[Http(Get|Post|Put|Delete|Patch)(?:\(\s*"([^"]*)"\s*\))?\]'), 'method_path'),
    ('http-route', re.compile(r'\.Map(Get|Post|Put|Delete|Patch)\(\s*"([^"]+)"'), 'method_path'),
    # Go net/http / Gin / Echo / Chi / Fiber
    ('http-route', re.compile(r'\b(?:\w+\.)?(HandleFunc|GET|POST|PUT|DELETE|PATCH|Get|Post|Put|Delete|Patch)\(\s*"(/[^"]*)"'), 'method_path'),
    # JS/TS Azure Functions v4
    ('azure-function', re.compile(r'\bapp\.(http|timer|serviceBusQueue|serviceBusTopic|storageQueue|storageBlob|eventHub|cosmosDB)\(\s*["\']([^"\']+)["\']'), 'trigger_name'),
    # C# Azure Functions
    ('azure-function', re.compile(r'\[Function(?:Name)?\(\s*"([^"]+)"\s*\)\]'), 'func_name'),
    # JS/TS Lambda handlers
    ('lambda-handler', re.compile(r'\b(?:export\s+(?:const|async\s+function|function)\s+(handler|lambdaHandler)|exports\.(handler|lambdaHandler)\s*=)'), 'func_name'),
    # Java / Spring message & scheduled listeners
    ('event-consumer', re.compile(r'@(SqsListener|KafkaListener|RabbitListener|EventListener|Scheduled)\(([^)\n]{0,120})'), 'trigger_args'),
    # Go Lambda start
    ('lambda-handler', re.compile(r'\blambda\.Start\(\s*([\w.]+)\s*\)'), 'func_name'),
]

ENV_PATTERNS = [
    re.compile(r'os\.environ(?:\.get)?\(\s*["\']([A-Z][A-Z0-9_]{1,60})["\']'),
    re.compile(r'os\.environ\[\s*["\']([A-Z][A-Z0-9_]{1,60})["\']\s*\]'),
    re.compile(r'os\.getenv\(\s*["\']([A-Z][A-Z0-9_]{1,60})["\']'),
    re.compile(r'process\.env\.([A-Z][A-Z0-9_]{1,60})\b'),
    re.compile(r'process\.env\[\s*["\']([A-Z][A-Z0-9_]{1,60})["\']\s*\]'),
    re.compile(r'os\.Getenv\(\s*"([A-Z][A-Z0-9_]{1,60})"\s*\)'),
    re.compile(r'Environment\.GetEnvironmentVariable\(\s*"([A-Z][A-Z0-9_]{1,60})"\s*\)'),
    re.compile(r'System\.getenv\(\s*"([A-Z][A-Z0-9_]{1,60})"\s*\)'),
]

AWS_SDK_PATTERNS = [
    re.compile(r'boto3\.(?:client|resource)\(\s*["\']([a-z0-9-]+)["\']'),
    re.compile(r'@aws-sdk/client-([a-z0-9-]+)'),
    re.compile(r'\bnew\s+AWS\.([A-Z][A-Za-z0-9]+)\b'),
    re.compile(r'github\.com/aws/aws-sdk-go(?:-v2)?/service/([a-z0-9]+)'),
]

AZURE_SDK_PATTERNS = [
    re.compile(r'@azure/([a-z0-9-]+)'),
    re.compile(r'\bfrom\s+azure\.([a-z0-9_.]+)\s+import\b'),
    re.compile(r'\bimport\s+azure\.([a-z0-9_.]+)'),
    re.compile(r'\bAzure\.(Storage|Messaging\.ServiceBus|Security\.KeyVault|Data\.Tables|Cosmos|Identity|Monitor)\b'),
]

DATASTORE_PATTERNS = [
    ('postgres', re.compile(r'\b(psycopg2?|asyncpg|pg\.Pool|pg\.Client|Npgsql|postgres(?:ql)?://)', re.I)),
    ('mysql', re.compile(r'\b(pymysql|mysql2?|MySqlConnection|mysql://)', re.I)),
    ('mssql', re.compile(r'\b(pyodbc|tedious|mssql|SqlConnection|sqlserver://)', re.I)),
    ('mongodb', re.compile(r'\b(pymongo|mongoose|MongoClient|mongodb(?:\+srv)?://)', re.I)),
    ('redis', re.compile(r'\b(ioredis|redis\.Redis|createClient|StackExchange\.Redis|rediss?://)', re.I)),
    ('kafka', re.compile(r'\b(kafkajs|confluent_kafka|KafkaProducer|KafkaConsumer|@KafkaListener)', re.I)),
    ('amqp', re.compile(r'\b(amqplib|pika|RabbitListener|amqps?://)', re.I)),
    ('opensearch/es', re.compile(r'\b(opensearchpy|@opensearch-project/opensearch|@elastic/elasticsearch|Elasticsearch)\b')),
    ('graphql', re.compile(r'\b(ApolloServer|strawberry\.Schema|graphene\.Schema)\b')),
    ('grpc', re.compile(r'\b(grpc\.server|@grpc/grpc-js|google\.golang\.org/grpc)\b')),
]

URL_HOST_RE = re.compile(r'https?://(?:[^/\s@"\'`]+@)?([a-z0-9][a-z0-9.-]*\.[a-z]{2,})(?::\d+)?', re.I)
NEXT_DEF_RE = re.compile(r'^\s*(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(')
IAC_RES_RE = re.compile(r'^\s*resource\s+"((?:aws|azurerm)_[a-z0-9_]+)"\s+"([^"]+)"', re.M)
CFN_HANDLER_RE = re.compile(r'^\s*Handler\s*:\s*([^\s#]+)', re.M)
SLS_HANDLER_RE = re.compile(r'^\s*handler\s*:\s*([^\s#]+)', re.M)


def norm_name(s):
    return re.sub(r'[^a-z0-9]+', '', (s or '').lower())


def is_secret_file(path):
    return bool(SECRET_FILE_RE.search(path.name))


def git_remote(repo_dir):
    cfg = repo_dir / '.git' / 'config'
    if not cfg.is_file():
        return None
    try:
        text = cfg.read_text(encoding='utf-8', errors='ignore')
    except OSError:
        return None
    m = re.search(r'\[remote\s+"origin"\][^\[]*?url\s*=\s*(.+)', text, re.S)
    if not m:
        return None
    url = m.group(1).strip()
    # Strip any embedded credentials in HTTPS git URLs
    return re.sub(r'(https?://)[^/\s@]+@', r'\1', url)


def discover_repos(roots, explicit_repos):
    """Return list of (name, Path, explicit_services) tuples."""
    found = {}
    for name, meta in (explicit_repos or {}).items():
        if isinstance(meta, str):
            p, svcs = Path(meta).expanduser(), []
        else:
            p, svcs = Path(meta.get('path', '')).expanduser(), list(meta.get('services') or [])
        if p.is_dir():
            found[str(p.resolve())] = (name, p.resolve(), svcs)
    for r in roots:
        root = Path(r).expanduser()
        if not root.is_dir():
            continue
        if (root / '.git').exists():
            key = str(root.resolve())
            found.setdefault(key, (root.name, root.resolve(), []))
            continue
        for child in sorted(root.iterdir()):
            if not child.is_dir() or child.name.startswith('.') or child.name in SKIP_DIRS:
                continue
            key = str(child.resolve())
            found.setdefault(key, (child.name, child.resolve(), []))
    return list(found.values())


def scan_file(rel_path, text):
    """Extract functions/handlers, env var names, and outbound dependency hints from one file."""
    functions = []
    lines = text.splitlines()

    # Next.js App Router / Pages API convention
    posix = rel_path.as_posix()
    m_next = re.search(r'(?:^|/)app/(api/.*)/route\.[jt]sx?$', posix)
    if m_next:
        route_path = '/' + m_next.group(1)
        for m in re.finditer(r'export\s+(?:async\s+)?function\s+(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\b', text):
            line = text.count('\n', 0, m.start()) + 1
            functions.append({"kind": "http-route", "name": f"{m.group(1)} {route_path}", "file": posix, "line": line})
    elif re.search(r'(?:^|/)pages/(api/[^.]+)\.[jt]sx?$', posix):
        m_pg = re.search(r'(?:^|/)pages/(api/[^.]+)\.[jt]sx?$', posix)
        functions.append({"kind": "http-route", "name": f"ANY /{m_pg.group(1)}", "file": posix, "line": 1})

    # Azure Functions v3 function.json
    if rel_path.name == 'function.json':
        try:
            doc = json.loads(text)
            bindings = doc.get('bindings') or []
            trigs = [f"{b.get('type')}({b.get('route') or b.get('queueName') or b.get('topicName') or b.get('schedule') or ''})"
                     for b in bindings if 'trigger' in (b.get('type') or '').lower()]
            if trigs:
                functions.append({"kind": "azure-function", "name": rel_path.parent.name, "trigger": ', '.join(trigs), "file": posix, "line": 1})
        except ValueError:
            pass

    if rel_path.suffix.lower() not in ('.json',):
        for kind, pat, mode in ROUTE_PATTERNS:
            for m in pat.finditer(text):
                line = text.count('\n', 0, m.start()) + 1
                if mode == 'method_path':
                    method = m.group(1).upper().replace('MAPPING', '').replace('HANDLEFUNC', 'ANY')
                    path = m.group(2) if m.lastindex >= 2 and m.group(2) is not None else ''
                    # Look ahead slightly for Python function name
                    fn_name = None
                    if rel_path.suffix == '.py':
                        for nxt in lines[line:line + 4]:
                            dm = NEXT_DEF_RE.match(nxt)
                            if dm:
                                fn_name = dm.group(1)
                                break
                    entry = {"kind": kind, "name": f"{method} {path}".strip(), "file": posix, "line": line}
                    if fn_name:
                        entry["handler"] = fn_name
                    functions.append(entry)
                elif mode == 'path_handler':
                    functions.append({"kind": kind, "name": f"ROUTE /{m.group(1).lstrip('/')}", "handler": m.group(2), "file": posix, "line": line})
                elif mode == 'trigger_args':
                    fn_name = None
                    if rel_path.suffix == '.py':
                        for nxt in lines[line:line + 4]:
                            dm = NEXT_DEF_RE.match(nxt)
                            if dm:
                                fn_name = dm.group(1)
                                break
                    entry = {"kind": kind, "name": fn_name or m.group(1), "trigger": f"{m.group(1)}({m.group(2).strip()[:60]})", "file": posix, "line": line}
                    functions.append(entry)
                elif mode == 'trigger_name':
                    functions.append({"kind": kind, "name": m.group(2), "trigger": m.group(1), "file": posix, "line": line})
                elif mode == 'decorator_next_def':
                    fn_name = None
                    for nxt in lines[line:line + 4]:
                        dm = NEXT_DEF_RE.match(nxt)
                        if dm:
                            fn_name = dm.group(1)
                            break
                    if fn_name:
                        functions.append({"kind": kind, "name": fn_name, "file": posix, "line": line})
                elif mode == 'func_name':
                    fn_name = next((g for g in m.groups() if g), 'handler')
                    functions.append({"kind": kind, "name": fn_name, "file": posix, "line": line})

    # IaC handler declarations (SAM/CFN, Serverless)
    if rel_path.suffix.lower() in ('.yml', '.yaml'):
        for pat in (CFN_HANDLER_RE, SLS_HANDLER_RE):
            for m in pat.finditer(text):
                line = text.count('\n', 0, m.start()) + 1
                functions.append({"kind": "iac-handler", "name": m.group(1).strip('"\''), "file": posix, "line": line})

    envs = set()
    for pat in ENV_PATTERNS:
        envs.update(pat.findall(text))

    aws_svcs = set()
    for pat in AWS_SDK_PATTERNS:
        aws_svcs.update(x.lower() for x in pat.findall(text))

    azure_svcs = set()
    for pat in AZURE_SDK_PATTERNS:
        azure_svcs.update(x.lower() for x in pat.findall(text))

    datastores = {name for name, pat in DATASTORE_PATTERNS if pat.search(text)}

    ext_hosts = set()
    for m in URL_HOST_RE.finditer(text):
        host = m.group(1).lower().rstrip('.')
        if host not in IGNORE_HOSTS and not any(host.endswith('.' + ih) for ih in IGNORE_HOSTS):
            ext_hosts.add(host)

    iac_resources = []
    if rel_path.suffix.lower() == '.tf':
        for m in IAC_RES_RE.finditer(text):
            iac_resources.append({"type": m.group(1), "name": m.group(2), "file": posix})

    return {
        "functions": functions,
        "env_names": sorted(envs),
        "aws_sdk": sorted(aws_svcs),
        "azure_sdk": sorted(azure_svcs),
        "datastores": sorted(datastores),
        "external_hosts": sorted(ext_hosts),
        "iac_resources": iac_resources,
    }


def scan_repo(name, repo_dir, explicit_services):
    langs, descriptors = set(), []
    functions, env_names, aws_sdk, azure_sdk, datastores, external_hosts, iac_resources = [], set(), set(), set(), set(), set(), []
    per_file_deps = {}
    scanned = skipped_secret = 0

    for root, dirs, files in _walk_bounded(repo_dir):
        for fname in sorted(files):
            fpath = Path(root) / fname
            rel = fpath.relative_to(repo_dir)
            if is_secret_file(fpath):
                skipped_secret += 1
                continue
            fl = fname.lower()
            if fl == 'dockerfile' or fl.startswith('dockerfile.') or fl in (
                'docker-compose.yml', 'docker-compose.yaml', 'serverless.yml', 'serverless.yaml',
                'template.yaml', 'template.yml', 'cdk.json', 'samconfig.toml', 'host.json',
                'azure-pipelines.yml', 'chart.yaml',
            ) or (rel.parts[:2] == ('.github', 'workflows') and fl.endswith(('.yml', '.yaml'))):
                descriptors.append(rel.as_posix())
            ext = fpath.suffix.lower()
            if ext not in CODE_EXTS and fl != 'dockerfile':
                continue
            if ext in ('.py',): langs.add('python')
            elif ext in ('.ts', '.tsx'): langs.add('typescript')
            elif ext in ('.js', '.jsx', '.mjs', '.cjs'): langs.add('javascript')
            elif ext == '.go': langs.add('go')
            elif ext == '.cs': langs.add('csharp')
            elif ext in ('.java', '.kt'): langs.add('jvm')
            elif ext == '.tf': langs.add('terraform')
            elif ext == '.bicep': langs.add('bicep')

            try:
                if fpath.stat().st_size > MAX_FILE_BYTES:
                    continue
                text = fpath.read_text(encoding='utf-8', errors='ignore')
            except OSError:
                continue
            scanned += 1
            if scanned > MAX_FILES_PER_REPO:
                break
            res = scan_file(rel, text)
            functions.extend(res['functions'])
            env_names.update(res['env_names'])
            aws_sdk.update(res['aws_sdk'])
            azure_sdk.update(res['azure_sdk'])
            datastores.update(res['datastores'])
            external_hosts.update(res['external_hosts'])
            iac_resources.extend(res['iac_resources'])
            if res['functions'] or res['aws_sdk'] or res['azure_sdk'] or res['datastores'] or res['external_hosts']:
                per_file_deps[rel.as_posix()] = {
                    k: res[k] for k in ('aws_sdk', 'azure_sdk', 'datastores', 'external_hosts', 'env_names') if res[k]
                }

    # Deduplicate functions by (kind, name, file, line)
    seen_fn, uniq_fn = set(), []
    for fn in functions:
        key = (fn.get('kind'), fn.get('name'), fn.get('file'), fn.get('line'))
        if key not in seen_fn:
            seen_fn.add(key)
            uniq_fn.append(fn)

    return {
        "name": name,
        "path": str(repo_dir),
        "remote": git_remote(repo_dir),
        "explicit_services": explicit_services,
        "languages": sorted(langs),
        "deployment_files": sorted(set(descriptors)),
        "files_scanned": scanned,
        "secret_files_skipped": skipped_secret,
        "functions": uniq_fn[:400],
        "function_count": len(uniq_fn),
        "env_names": sorted(env_names),
        "outbound": {
            "aws_sdk": sorted(aws_sdk),
            "azure_sdk": sorted(azure_sdk),
            "datastores": sorted(datastores),
            "external_hosts": sorted(external_hosts)[:100],
        },
        "file_dependencies": per_file_deps,
        "iac_resources": iac_resources[:200],
    }


def _walk_bounded(repo_dir):
    import os
    for root, dirs, files in os.walk(repo_dir):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith('.git'))
        yield root, dirs, files


def cloud_services_from_runs(run_dirs):
    """Extract deployed compute services from topology.json across one or more run directories."""
    services = []
    for run in run_dirs:
        topo = load(run / 'topology.json')
        if not topo:
            continue
        provider, account = topo.get('provider'), topo.get('account')
        if provider == 'aws':
            for reg in topo.get('regions', []):
                r = reg.get('region')
                for s in reg.get('ecs_services', []):
                    imgs = [c.get('image', '').split('/')[-1].split(':')[0] for c in s.get('containers') or [] if c.get('image')]
                    envs = sorted({e for c in s.get('containers') or [] for e in (c.get('env_names') or []) + (c.get('secret_names') or [])})
                    services.append({
                        "key": f"ecs:{s['id']}", "provider": "aws", "account": account, "region": r,
                        "kind": "ecs service", "name": s['id'], "cluster": s.get('cluster'),
                        "role": s.get('task_role'), "images": imgs, "env_names": envs,
                        "subnets": s.get('subnets', []), "security_groups": s.get('security_groups', []),
                        "target_groups": s.get('target_groups', []), "public_ip": s.get('public_ip'),
                    })
                for fn in reg.get('lambda_functions', []):
                    services.append({
                        "key": f"lambda:{fn['id']}", "provider": "aws", "account": account, "region": r,
                        "kind": "lambda", "name": fn['id'], "handler": fn.get('handler'), "runtime": fn.get('runtime'),
                        "role": fn.get('role'), "env_names": fn.get('env_names', []),
                        "vpc": fn.get('vpc'), "subnets": fn.get('subnets', []), "security_groups": fn.get('security_groups', []),
                    })
        elif provider == 'azure':
            for sub in topo.get('subscriptions', []):
                sname = sub.get('subscription')
                for a in sub.get('apps', []):
                    k = 'functionapp' if a.get('kind') == 'function app' else 'webapp'
                    services.append({
                        "key": f"{k}:{a['name']}", "provider": "azure", "account": account, "region": sname,
                        "kind": a.get('kind'), "name": a['name'], "hostname": a.get('hostname'),
                        "role": a.get('identity'), "env_names": [],
                        "vnet_subnet": a.get('vnet_subnet'), "public_network": a.get('public_network'),
                    })
    return services


def correlate(services, repos):
    """Match deployed cloud services to scanned repositories."""
    correlations, matched_repo_names, unmatched_cloud = [], set(), []
    for svc in services:
        best = None
        svc_norm = norm_name(svc['name'])
        svc_tokens = {svc_norm} | {norm_name(i) for i in svc.get('images', []) if i}
        svc_envs = set(svc.get('env_names', [])) - GENERIC_ENVS
        handler_stem = (svc.get('handler') or '').split('.')[0].replace('\\', '/').lower()

        for repo in repos:
            score, reason = 0, None
            if svc['key'] in repo['explicit_services'] or svc['name'] in repo['explicit_services']:
                score, reason = 100, 'explicit'
            elif handler_stem and any(
                fn.get('file', '').lower().endswith((handler_stem + '.py', handler_stem + '.js', handler_stem + '.ts'))
                or fn.get('name', '').lower().startswith(handler_stem + '.')
                for fn in repo['functions']
            ):
                score, reason = 85, f'handler:{svc.get("handler")}'
            else:
                rnorm = norm_name(repo['name'])
                if rnorm and any(t and (rnorm == t or (len(rnorm) >= 4 and (rnorm in t or t in rnorm))) for t in svc_tokens):
                    score, reason = 70, 'name-match'
                elif svc_envs:
                    overlap = sorted(svc_envs & (set(repo['env_names']) - GENERIC_ENVS))
                    if len(overlap) >= 2:
                        score, reason = 50 + min(len(overlap) * 5, 25), f'env-overlap({len(overlap)}): {", ".join(overlap[:5])}'
            if score and (best is None or score > best[0]):
                best = (score, reason, repo)

        if best:
            score, reason, repo = best
            matched_repo_names.add(repo['name'])
            correlations.append({
                "service": svc,
                "repo": repo['name'],
                "repo_path": repo['path'],
                "match_reason": reason,
                "confidence": "high" if score >= 80 else "medium",
                "function_count": repo['function_count'],
                "outbound": repo['outbound'],
            })
        else:
            unmatched_cloud.append(svc)

    unmatched_repos = [
        {"name": r['name'], "path": r['path'], "languages": r['languages'], "function_count": r['function_count']}
        for r in repos if r['name'] not in matched_repo_names
    ]
    return correlations, unmatched_cloud, unmatched_repos


def main():
    ap = argparse.ArgumentParser(description='Scan application repositories (read-only) and correlate with cloud topology.')
    ap.add_argument('--roots', help='comma-separated code root directories (defaults to code_roots in local config)')
    ap.add_argument('--runs', nargs='*', default=[], help='audit run directories containing topology.json')
    ap.add_argument('--out', required=True, help='output JSON file path (e.g. <run-dir>/repo-map.json)')
    a = ap.parse_args()

    cfg = config()
    roots = [r.strip() for r in a.roots.split(',') if r.strip()] if a.roots else list(cfg.get('code_roots') or [])
    explicit = cfg.get('repos') or {}
    repo_specs = discover_repos(roots, explicit)
    if not repo_specs:
        print("no repositories found (set code_roots or repos in local config, or pass --roots)", file=sys.stderr)

    repos = [scan_repo(name, path, svcs) for name, path, svcs in repo_specs]
    run_dirs = [Path(r).expanduser() for r in a.runs]
    services = cloud_services_from_runs(run_dirs)
    correlations, unmatched_cloud, unmatched_repos = correlate(services, repos)

    result = {
        "generated": time.strftime('%Y-%m-%dT%H:%M:%S%z'),
        "roots": [str(Path(r).expanduser()) for r in roots],
        "runs": [str(r) for r in run_dirs],
        "summary": {
            "repos_scanned": len(repos),
            "functions_discovered": sum(r['function_count'] for r in repos),
            "cloud_services_inspected": len(services),
            "matched_services": len(correlations),
            "unmatched_cloud_services": len(unmatched_cloud),
            "unmatched_repos": len(unmatched_repos),
            "secret_files_skipped": sum(r['secret_files_skipped'] for r in repos),
        },
        "correlations": correlations,
        "unmatched_cloud_services": unmatched_cloud,
        "unmatched_repos": unmatched_repos,
        "repos": repos,
    }
    out = Path(a.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(scrub(result), indent=1, default=str), encoding='utf-8')
    s = result['summary']
    print(f"repo-map -> {out}   repos:{s['repos_scanned']}  functions:{s['functions_discovered']}  "
          f"matched:{s['matched_services']}/{s['cloud_services_inspected']}  "
          f"unmatched_cloud:{s['unmatched_cloud_services']}  secret_files_skipped:{s['secret_files_skipped']}")


if __name__ == '__main__':
    main()

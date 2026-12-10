"""Shared helpers for the check and map scripts."""
import calendar, json, os, time
from datetime import datetime, timezone
from pathlib import Path


def config():
    """Local settings (accounts, environments, profile names). Never stored in the skill itself.

    Looked up in order: $CLOUD_AUDIT_CONFIG, ~/.config/cloud-audit/config.json, then a config.json
    beside the skill (git-ignored). See config.example.json for the shape. Missing is fine.
    """
    for p in (os.environ.get('CLOUD_AUDIT_CONFIG'), '~/.config/cloud-audit/config.json', str(Path(__file__).parent.parent / 'config.json')):
        if p and Path(p).expanduser().exists():
            return json.loads(Path(p).expanduser().read_text(encoding='utf-8'))
    return {}


SEV = ['critical', 'high', 'medium', 'low', 'info']


def has_data(path):
    """True when a collected JSON file exists and succeeded (not missing, errored, or blocked)."""
    try:
        d = json.loads(Path(path).read_text(encoding='utf-8'))
    except Exception:
        return False
    return not (isinstance(d, dict) and ('_error' in d or '_blocked' in d))


def load(path, default=None):
    """Read a collected file. Errors, refusals and 'not configured' markers come back as the default."""
    try:
        d = json.loads(Path(path).read_text(encoding='utf-8'))
    except Exception:
        return {} if default is None else default
    if isinstance(d, dict) and ('_error' in d or '_blocked' in d):
        return {} if default is None else default
    return d


def not_configured(path):
    try:
        d = json.loads(Path(path).read_text(encoding='utf-8'))
        return isinstance(d, dict) and '_not_configured' in d
    except Exception:
        return False


def aslist(x):
    return x if isinstance(x, list) else ([] if x is None else [x])


def days_since(ts):
    """Days since an ISO UTC timestamp or Unix epoch; None when absent or a placeholder such as N/A."""
    if ts is None:
        return None
    if isinstance(ts, (int, float)):
        return int((time.time() - float(ts)) / 86400)
    s = str(ts).strip()
    if not s or s in ('N/A', 'no_information', 'not_supported', 'None'):
        return None
    try:
        return int((time.time() - float(s)) / 86400)
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(s[:-1] + '+00:00' if s.endswith('Z') else s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int((time.time() - dt.timestamp()) / 86400)
    except ValueError:
        pass
    try:
        t = time.strptime(s[:19], '%Y-%m-%dT%H:%M:%S')
    except ValueError:
        return None
    return int((time.time() - calendar.timegm(t)) / 86400)


class Findings:
    def __init__(self, provider, account, catalog):
        self.provider, self.account, self.catalog, self.items = provider, account, catalog, []

    def add(self, check, severity, title, resource, detail, file=None, region='global', extra=None):
        ref, category, why, fix = self.catalog[check]
        f = {"id": f"{self.provider}:{self.account}:{region}:{check}:{resource}", "check": check, "ref": ref,
             "severity": severity, "category": category, "title": title, "provider": self.provider,
             "account": self.account, "region": region, "resource": resource,
             "evidence": {"file": str(file) if file else None, "detail": detail},
             "why": why, "fix": fix, "source": "script", "status": "unverified"}
        if extra:
            f.update(extra)
        self.items.append(f)

    def write(self, path):
        self.items.sort(key=lambda f: (SEV.index(f['severity']), f['category'], f['title']))
        counts = {s: sum(1 for f in self.items if f['severity'] == s) for s in SEV}
        Path(path).write_text(json.dumps({"provider": self.provider, "account": self.account,
                                          "generated": time.strftime('%Y-%m-%dT%H:%M:%S%z'),
                                          "counts": counts, "findings": self.items}, indent=1), encoding='utf-8')
        print(f"{len(self.items)} findings -> {path}   " + '  '.join(f"{s}:{n}" for s, n in counts.items()))
        for f in self.items:
            if f['severity'] in ('critical', 'high'):
                print(f"  [{f['severity'].upper():8}] {f['region']:12} {f['title']}")

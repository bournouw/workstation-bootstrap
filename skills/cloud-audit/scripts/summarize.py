#!/usr/bin/env python3
"""Apply the analyst's review to the script findings, rank across accounts, and diff against the last run.

usage: summarize.py <run-dir> [<run-dir> ...] [--out combined.json]

Each run directory holds findings.json (from check_*.py) and, after the analyst
pass, review.json:

  {"reviewed": {"<finding id>": {"status": "confirmed" | "false-positive" | "accepted-risk",
                                  "severity": "high",            # optional override
                                  "reason": "why the severity or status changed",
                                  "context": "what this resource is / who uses it"}},
   "added": [ {finding objects the scripts cannot produce: check, severity, category, title,
               resource, region, evidence{file,detail}, why, fix} ]}

Keeping the review separate from the script output means a re-run never loses
the analyst's judgement, and a reader can see exactly what a human-level pass
changed and why.

Ranking: severity, then production before non-production (from the local config, see config.example.json), then
category in the order identity, network, data, logging, continuity, hygiene.
"""
import argparse, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import config  # noqa: E402

SEV = ['critical', 'high', 'medium', 'low', 'info']
CAT = ['identity', 'network', 'data', 'logging', 'continuity', 'hygiene']
HERE = Path(__file__).parent


def _run_finding_ids(run_dir):
    ids = {f['id'] for f in json.loads((run_dir / 'findings.json').read_text(encoding='utf-8'))['findings']}
    fp_path = run_dir / 'footprint-findings.json'
    if fp_path.exists():
        ids |= {f['id'] for f in json.loads(fp_path.read_text(encoding='utf-8'))['findings']}
    return ids


def main():
    ap = argparse.ArgumentParser(description='Apply analyst review, rank findings across runs, and diff against the previous run.')
    ap.add_argument('runs', nargs='+', help='audit run directories')
    ap.add_argument('--out', help='optional path for combined ranked JSON')
    a = ap.parse_args()
    out = a.out
    cfg = config()
    envs = {k: v for k, v in cfg.get('accounts', {}).items()}
    combined, report = [], []
    for run in map(lambda p: Path(p).expanduser(), a.runs):
        data = json.loads((run / 'findings.json').read_text(encoding='utf-8'))
        review = json.loads((run / 'review.json').read_text(encoding='utf-8')) if (run / 'review.json').exists() else {}
        if (run / 'footprint-findings.json').exists():   # public-footprint findings from footprint.py
            data['findings'] += json.loads((run / 'footprint-findings.json').read_text(encoding='utf-8'))['findings']
        acct = envs.get(data['account'], {})
        items = []
        for f in data['findings']:
            r = review.get('reviewed', {}).get(f['id'])
            if r:
                f['status'] = r.get('status', 'confirmed')
                if r.get('severity') and r['severity'] != f['severity']:
                    f['script_severity'], f['severity'] = f['severity'], r['severity']
                f['review_reason'], f['context'] = r.get('reason'), r.get('context')
            items.append(f)
        for f in review.get('added', []):
            f.setdefault('id', f"{data['provider']}:{data['account']}:{f.get('region', 'global')}:{f.get('check', 'analyst')}:{f.get('resource')}")
            f.update({"provider": data['provider'], "account": data['account'], "source": f.get('source', 'analyst'), "status": f.get('status', 'confirmed')})
            items.append(f)
        for f in items:
            scope = envs.get(f.get('subscription_id')) or acct
            f['account_name'], f['environment'] = scope.get('name', data['account']), scope.get('env', 'unknown')
        # diff against the previous dated run of the same account
        prev = sorted(p for p in run.parent.iterdir() if p.is_dir() and p.name < run.name and (p / 'findings.json').exists())
        new = resolved = None
        if prev:
            old_ids = _run_finding_ids(prev[-1])
            now_ids = {f['id'] for f in data['findings']}
            new, resolved = sorted(now_ids - old_ids), sorted(old_ids - now_ids)
            for f in items:
                f['new_since_last_run'] = f['id'] in new
        live = [f for f in items if f.get('status') != 'false-positive']
        unverified = [f for f in live if f['severity'] in ('critical', 'high') and f.get('status') == 'unverified']
        report.append({"run": str(run), "account": data['account'], "name": acct.get('name'), "findings": len(live),
                       "false_positives": len(items) - len(live), "unverified_critical_high": len(unverified),
                       "previous_run": str(prev[-1]) if prev else None, "new": new, "resolved": resolved})
        combined += live
    combined.sort(key=lambda f: (SEV.index(f['severity']), 0 if f['environment'] == 'prod' else 1,
                                 CAT.index(f['category']) if f.get('category') in CAT else 9, f['title']))
    counts = {s: sum(1 for f in combined if f['severity'] == s) for s in SEV}
    result = {"runs": report, "counts": counts, "findings": combined}
    if out:
        Path(out).expanduser().write_text(json.dumps(result, indent=1), encoding='utf-8')
    print('  '.join(f"{s}:{n}" for s, n in counts.items()))
    for r in report:
        print(f"{r['name'] or r['account']}: {r['findings']} findings, {r['false_positives']} false positives removed, "
              f"{r['unverified_critical_high']} critical/high still unverified" +
              (f", {len(r['new'])} new and {len(r['resolved'])} resolved since {Path(r['previous_run']).name}" if r['previous_run'] else ", first run"))
    for i, f in enumerate(combined[:25], 1):
        print(f"{i:>2}. [{f['severity']:8}] {f['account_name']:<10} {f['title'][:110]}" + ('  (unverified)' if f.get('status') == 'unverified' else ''))


if __name__ == '__main__':
    main()

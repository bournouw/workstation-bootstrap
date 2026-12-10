"""Redact secret-looking values before anything is written to disk.

The collectors only make metadata calls, but metadata still carries secrets:
task-definition and Lambda environment variables, EC2 user data, stack
parameters, app settings. Values are replaced with a length marker so the
audit can still say "a secret is stored here" without holding the secret.
"""
import json, re, sys

SENS = re.compile(r'(pass(word)?|secret|token|api[_-]?key|private[_-]?key|credential|conn(ection)?[_-]?str|sas[_-]?token|shared[_-]?access)', re.I)
CRED_URI = re.compile(r'://[^/\s:@]+:[^/\s@]+@|[?&](sig|token|key|api[_-]?key|access_token|secret)=', re.I)
SAFE_EXACT = {'httptokens'}
SAFE_SUFFIX = ('arn', 'name', 'id', 'ids', 'enabled', 'type', 'status', 'required', 'policy', 'length',
               'uri', 'url', 'version', 'count', 'date', 'datetime', 'expiry', 'hint', 'at', 'days')
# containers whose children are name/value pairs (list of {name, value}) or flat dicts holding application config
CONTAINERS = {'Environment', 'environment', 'environmentVariables', 'EnvironmentVariables', 'stageVariables',
              'StageVariables', 'environmentFiles', 'appSettings', 'connectionStrings', 'Parameters'}
MAP_CONTAINERS = {'Variables', 'variables', 'stageVariables', 'StageVariables',
                  'environmentVariables', 'EnvironmentVariables', 'appSettings', 'connectionStrings'}
ALWAYS = {'UserData', 'userData', 'customData', 'ParameterValue', 'SecretString', 'SecretBinary',
          'MasterUserPassword', 'AuthToken', 'adminPassword', 'administratorLoginPassword',
          'protectedSettings', 'primaryKey', 'secondaryKey', 'primaryConnectionString',
          'secondaryConnectionString', 'secretText', 'clientSecret', 'sasToken'}


def _red(v):
    return f"<redacted len={len(v)}>" if isinstance(v, str) else "<redacted>"


def scrub(o, in_container=False):
    if isinstance(o, dict):
        out = {}
        for k, v in o.items():
            kl = k.lower()
            if in_container and kl in ('value', 'parametervalue'):
                out[k] = _red(v)
            elif k in ALWAYS:
                out[k] = _red(v)
            elif k in MAP_CONTAINERS and isinstance(v, dict):
                out[k] = {kk: _red(vv) for kk, vv in v.items()}
            elif k in CONTAINERS:
                out[k] = scrub(v, True)
            elif isinstance(v, str) and v and CRED_URI.search(v):
                out[k] = _red(v)
            elif isinstance(v, str) and v and kl not in SAFE_EXACT and SENS.search(k) and not kl.endswith(SAFE_SUFFIX):
                out[k] = _red(v)
            else:
                out[k] = scrub(v, in_container)
        return out
    if isinstance(o, list):
        return [scrub(x, in_container) for x in o]
    return o


if __name__ == '__main__':
    raw = sys.stdin.read()
    try:
        json.dump(scrub(json.loads(raw)), sys.stdout, indent=1, default=str)
    except Exception:
        json.dump({"_error": raw[:300]}, sys.stdout)

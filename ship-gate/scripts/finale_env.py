"""Build the finale service settings from the live service, for `gcloud run deploy ship-gate-finale`.

Run in Cloud Shell after:
  gcloud run services describe ship-gate --region=us-central1 --format=json > /tmp/sg.json

Writes /tmp/finale-env.yaml (plain env, with the finale overrides), /tmp/finale-secrets.txt (secret refs for
--set-secrets) and /tmp/finale-flags.txt (service account, memory, cpu). Prints names only, never values.
"""
import json
import sys

OVERRIDES = {
    "SHIPGATE_TRIAL": "1",
    "SHIPGATE_STATE_PREFIX": "finale",
    "SHIPGATE_PUBLIC_URL": "https://ship-gate-finale-387831123481.us-central1.run.app",
    "SHIPGATE_LIVE_MAX_SECONDS_DAY": "3600",
    "SHIPGATE_LIVE_MAX_SESSIONS": "60",
    "SHIPGATE_RL_LIVE_PER_10MIN": "10",
    "SHIPGATE_RL_LIVE_PER_DAY": "60",
}


def main(path: str = "/tmp/sg.json") -> int:
    template = json.load(open(path))["spec"]["template"]
    container = template["spec"]["containers"][0]
    env, secrets = {}, []
    for item in container.get("env", []):
        if "value" in item:
            env[item["name"]] = item["value"]
        elif "valueFrom" in item:
            ref = item["valueFrom"]["secretKeyRef"]
            secrets.append(f"{item['name']}={ref['name']}:{ref['key']}")
    env.update(OVERRIDES)
    limits = container.get("resources", {}).get("limits", {})
    flags = f"--memory={limits.get('memory', '512Mi')} --cpu={limits.get('cpu', '1')}"
    account = template["spec"].get("serviceAccountName", "")
    if account:
        flags += f" --service-account={account}"
    with open("/tmp/finale-env.yaml", "w") as out:
        out.writelines(f"{key}: {json.dumps(value)}\n" for key, value in env.items())
    with open("/tmp/finale-secrets.txt", "w") as out:
        out.write(",".join(secrets))
    with open("/tmp/finale-flags.txt", "w") as out:
        out.write(flags)
    print("env:", ", ".join(sorted(env)))
    print("secrets:", ", ".join(s.split("=")[0] for s in secrets) or "none")
    print("flags:", flags)
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))

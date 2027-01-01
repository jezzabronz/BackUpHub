"""Used by tests/tailnet.sh inside a container: api.py METHOD PATH [JSON]. Stays signed in between calls."""
import json, os, sys, httpx
jar = "/tmp/sid"
c = httpx.Client(base_url="https://127.0.0.1:8443/api", verify=False, timeout=90, cookies={"sid": open(jar).read()} if os.path.exists(jar) else {})
r = c.request(sys.argv[1], sys.argv[2], json=json.loads(sys.argv[3]) if len(sys.argv) > 3 else None)
if "sid" in r.cookies:
    open(jar, "w").write(r.cookies["sid"])
print(r.text)
sys.exit(r.status_code != 200)

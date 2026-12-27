import json, os, re, sys, urllib.error, urllib.request
from pathlib import Path

ROOT = Path(r"E:\stokscan_AI")
SQL = Path(__file__).with_name("saudi_corporate_actions.sql").read_text(encoding="utf-8")
RESULT = Path(__file__).with_name("saudi_corporate_actions_result.txt")

def log(msg):
    print(msg)
    with RESULT.open("a", encoding="utf-8") as f:
        f.write(msg + "\n")

def find_token():
    candidates = []
    for pattern in (".env", ".env.*", "*.env"):
        candidates.extend(ROOT.glob(pattern))
        candidates.extend(ROOT.glob("*/" + pattern))
    for path in sorted(set(candidates)):
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        m = re.search(r"(?m)^\s*SAUDI_SUPABASE_ACCESS_TOKEN\s*=\s*['\"]?([^'\"\r\n]+)", text)
        if m and m.group(1).strip():
            log(f"Found SAUDI_SUPABASE_ACCESS_TOKEN in {path.name} (value not printed).")
            return m.group(1).strip()
    return ""

def main():
    RESULT.write_text("", encoding="utf-8")
    token = find_token()
    if not token:
        log("ERROR: SAUDI_SUPABASE_ACCESS_TOKEN not found in local .env files.")
        return 1
    ref = "ughyugwlqbdxibklcddv"
    attempts = [
        (f"https://api.supabase.com/v1/projects/{ref}/database/migrations",
         {"name": "20261220110000_saudi_corporate_actions", "query": SQL}),
        (f"https://api.supabase.com/v1/projects/{ref}/database/query",
         {"query": SQL}),
    ]
    for url, payload in attempts:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                log(f"SUCCESS HTTP {resp.status} via {url.rsplit('/',1)[-1]}")
                return 0
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:500].replace(token, "[redacted]")
            log(f"FAILED HTTP {e.code} via {url.rsplit('/',1)[-1]}: {detail}")
        except Exception as e:
            log(f"FAILED {type(e).__name__}: {e}")
    return 1

if __name__ == "__main__":
    code = main()
    input("Done. Press Enter to close...")
    sys.exit(code)

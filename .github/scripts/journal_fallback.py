"""One independent Pages recovery attempt from the existing public mirror job."""
from datetime import datetime, timedelta, timezone
import json
import os
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ORG = "cheloveck4-netizen"
MAX = ORG + "/max-nutrition-autopost"
JOURNAL = ORG + "/max-nutrition-autopost-journal-prod"
ORIGIN = "https://natalya-journal-site.cheloveck4.workers.dev"
LOCAL = timezone(timedelta(hours=5))


def request(url, headers=None, data=None, missing=False):
    try:
        with urlopen(Request(url, headers={"User-Agent": "NatalyaJournalFallback/1.0", **(headers or {})}, data=data), timeout=12) as response:
            return response.read()
    except HTTPError as error:
        if missing and error.code == 404:
            return None
        raise RuntimeError(f"Remote request failed (HTTP {error.code})") from None
    except (URLError, TimeoutError):
        raise RuntimeError("Remote transport failed; result may be unknown") from None


def github(repo, path, token, branch="main", *, missing=False):
    headers = {"Accept": "application/vnd.github.raw+json", "Authorization": "Bearer " + token,
               "X-GitHub-Api-Version": "2022-11-28"}
    result = request(f"https://api.github.com/repos/{repo}/contents/{path}?ref={branch}",
                     headers, missing=missing)
    return json.loads(result) if result is not None else None


def absent_release(now, read, public):
    """Return last due authorized receipt missing at the confirmed origin."""
    local = now.astimezone(LOCAL).date()
    days = {(local - timedelta(days=i)).isoformat() for i in range(2)}
    manifest = read("queue/manifest.json")
    if manifest["version"] != 2 or read(manifest["master_gate"]).get("enabled") is not True:
        return None
    missing = []
    for batch in manifest["batches"]:
        if not any(batch["from"] <= day <= batch["through"] for day in days):
            continue
        gate = read(batch["gate"])
        if gate.get("enabled") is not True or (batch.get("requires") and not read(batch["requires"]).get("enabled")):
            continue
        legacy = batch.get("legacy")
        for post in read(batch["posts"]):
            slot = post["id"]
            if post["date"] not in days or not re.fullmatch(r"\d{4}-\d{2}-\d{2}_(morning|evening)", slot):
                continue
            if batch.get("allowlist") and slot not in gate.get("max_allowed_slots", []):
                continue
            if legacy:
                if "journal" not in batch.get("channels", []):
                    continue
            elif post.get("status") != "approved" or "journal" not in post.get("channels", []):
                continue
            when = datetime.fromisoformat(post["publish_at"])
            if not now - timedelta(hours=26) <= when <= now - timedelta(minutes=25):
                continue
            receipt = read("state/" + slot + ".json", True)
            if not receipt or receipt.get("status") != "sent" or not str(receipt.get("mid") or "").strip():
                continue
            if public("articles/max-" + slot.replace("_", "-") + ".html") is None:
                missing.append(when)
    return max(missing, default=None)


def action(deployments, target, now):
    for row in deployments:
        at = datetime.fromisoformat(row["created_on"].replace("Z", "+00:00"))
        stage = row["latest_stage"]
        name, status = stage["name"], stage["status"]
        if status in {"active", "running"} or (
                name == "queued" and status == "idle" and now - at <= timedelta(minutes=30)
                and row.get("deployment_trigger", {}).get("type") != "github:push"):
            return "active"
        if at >= target + timedelta(minutes=3) and name == "deploy" and status == "success":
            return "already_built"
        if at >= target and now - at <= timedelta(minutes=30) and status in {"failure", "failed", "error"}:
            return "recent_failure"
    return "start"


def main():
    read_token = os.environ.get("JOURNAL_FALLBACK_READ_TOKEN", "")
    pages_token = os.environ.get("JOURNAL_FALLBACK_PAGES_TOKEN", "")
    account = os.environ.get("JOURNAL_FALLBACK_ACCOUNT_ID", "")
    if not read_token or not pages_token or not re.fullmatch(r"[a-f0-9]{32}", account):
        print("::notice::Independent journal fallback awaits its scoped secrets and account variable.")
        return
    now = datetime.now(timezone.utc)
    # This job only complements the primary clock after its last scheduled attempts.
    if not (now.hour in {5, 6, 12, 13, 15, 16} and
            (now.hour not in {12, 15} or now.minute >= 49)):
        print("Outside the fallback wake-up window")
        return
    path = f"https://api.cloudflare.com/client/v4/accounts/{account}/pages/projects/natalya-journal-prod/deployments"
    headers = {"Authorization": "Bearer " + pages_token}
    public = lambda part: request(ORIGIN + "/" + part + "?recovery=" + now.strftime("%Y%m%d%H%M"),
                                  {"Cache-Control": "no-cache"}, missing=True)
    state = lambda: github(JOURNAL, "state.json", read_token, "journal-state")
    deploys = lambda: json.loads(request(path + "?env=production&per_page=10", headers))["result"]
    first = state()
    marker = public("journal-release.txt")
    if first.get("pending") is not None or not marker or first.get("confirmed") != marker.decode().strip():
        print("::warning::Journal has a pending or mismatched release; fallback withheld.")
        return
    target = absent_release(now, lambda name, missing=False: github(MAX, name, read_token, missing=missing), public)
    if target is None:
        print("Confirmed origin has no missing eligible regular articles.")
        return
    decision = action(deploys(), target, now)
    if decision != "start":
        print(f"::notice::Automatic journal fallback withheld: {decision}. Check origin after the build.")
        return
    if state() != first or action(deploys(), target, now) != "start":
        print("Journal build or checkpoint changed during preflight.")
        return
    boundary = "journal-fallback-main-2026"
    form = (f'--{boundary}\r\nContent-Disposition: form-data; name="branch"\r\n\r\nmain\r\n'
            f'--{boundary}--\r\n').encode()
    try:
        response = json.loads(request(path, {**headers, "Content-Type": f"multipart/form-data; boundary={boundary}"}, form))
        ident = (response.get("result") or {}).get("id")
    except (RuntimeError, ValueError):
        raise SystemExit("Pages POST unconfirmed. Verify deployment list before any retry.") from None
    if not response.get("success") or not isinstance(ident, str) or not re.fullmatch(r"[a-f0-9-]{36}", ident):
        raise SystemExit("Pages POST unconfirmed. Verify deployment list before any retry.")
    print("Independent Pages build accepted", ident)
    for _ in range(12):
        time.sleep(10)
        result = json.loads(request(path + "/" + ident, headers))["result"]["latest_stage"]
        if result["status"] in {"failure", "failed", "error", "canceled", "cancelled"}:
            raise SystemExit("Independent Pages build failed. Inspect its log before any retry.")
        if result["name"] == "deploy" and result["status"] == "success":
            print("Independent Pages build completed; the mirror will verify the origin hashes.")
            return
    print("::notice::Independent Pages build still running; next normal mirror will pick it up.")


if __name__ == "__main__":
    main()

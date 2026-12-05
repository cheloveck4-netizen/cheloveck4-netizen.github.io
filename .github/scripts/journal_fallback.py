"""One independent Pages recovery attempt from the existing public mirror job."""
from datetime import datetime, timedelta, timezone
import json
import os
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

ORG = "cheloveck4-netizen"
MAX = ORG + "/max-nutrition-autopost"
JOURNAL = ORG + "/max-nutrition-autopost-journal-prod"
ORIGIN = "https://natalya-journal-site.cheloveck4.workers.dev"
LOCAL = timezone(timedelta(hours=5))
CLOCK_MINUTES_UTC = (270, 295, 735, 765, 915, 945)
COOLDOWN = timedelta(minutes=45)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


opener = build_opener(NoRedirect())


def request(url, headers=None, data=None, missing=False):
    try:
        with opener.open(Request(url, headers={"User-Agent": "NatalyaJournalFallback/1.0", **(headers or {})}, data=data), timeout=12) as response:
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


def confirmed_paths(data, release):
    manifest = json.loads(data)
    if manifest.get("release") != release or not isinstance(manifest.get("files"), list):
        raise ValueError("Origin manifest does not match the confirmed release")
    paths = {entry["path"] for entry in manifest["files"]}
    if not {"articles/index.html", "pinterest.xml"} <= paths:
        raise ValueError("Origin manifest is incomplete")
    return paths


def registered_slots(registry, legacy, published):
    articles = registry.get("articles")
    if registry.get("version") != 1 or not isinstance(articles, dict):
        raise ValueError("Invalid journal article registry")
    if not isinstance(legacy, list):
        raise ValueError("Invalid archive registry")
    current = {
        slot for slot, entry in articles.items()
        if entry.get("status") == "exported"
        and entry.get("record", {}).get("path", "").removeprefix("/") in published
    }
    return current | {
        entry["sourceSlot"] for entry in legacy
        if entry.get("sourceSlot") and entry.get("path", "").removeprefix("/") in published
    }


def absent_release(now, read, public, published, registered=()):
    """Find a due, authorised, confirmed MAX receipt across the entire queue."""
    local = now.astimezone(LOCAL).date().isoformat()
    manifest = read("queue/manifest.json")
    if manifest["version"] != 2 or read(manifest["master_gate"]).get("enabled") is not True:
        return None
    candidates = []
    for batch in manifest["batches"]:
        if batch["from"] > local:
            continue
        gate = read(batch["gate"])
        if gate.get("enabled") is not True or (batch.get("requires") and not read(batch["requires"]).get("enabled")):
            continue
        for post in read(batch["posts"]):
            slot = post["id"]
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}_(morning|evening|promo)", slot) or post["date"] != slot[:10]:
                continue
            if not batch["from"] <= post["date"] <= min(local, batch["through"]):
                continue
            if batch.get("allowlist") and slot not in gate.get("max_allowed_slots", []):
                continue
            if batch.get("legacy"):
                if "journal" not in batch.get("channels", []):
                    continue
            elif post.get("status") != "approved" or not {"max", "journal"} <= set(post.get("channels", [])):
                continue
            when = datetime.fromisoformat(post["publish_at"])
            article = "articles/max-" + slot.replace("_", "-") + ".html"
            if when <= now - timedelta(minutes=25) and slot not in registered and article not in published:
                candidates.append((when, slot, article))
    for _, slot, article in sorted(candidates, reverse=True):
        receipt = read("state/" + slot + ".json", True)
        if receipt and receipt.get("status") == "sent" and str(receipt.get("mid") or "").strip() and public(article) is None:
            return slot
    return None


def near_primary(now):
    current = now.hour * 60 + now.minute
    return any(-3 <= current - minute <= 4 for minute in CLOCK_MINUTES_UTC)


def action(deployments, now):
    for row in deployments:
        at = datetime.fromisoformat(row["created_on"].replace("Z", "+00:00"))
        stage = row["latest_stage"]
        name, status = stage["name"], stage["status"]
        if status in {"active", "running"} or (
                name == "queued" and status == "idle" and now - at <= COOLDOWN
                and row.get("deployment_trigger", {}).get("type") != "github:push"):
            return "active"
    for row in deployments:
        stage = row["latest_stage"]
        since = stage.get("ended_on") or row["created_on"]
        if now - datetime.fromisoformat(since.replace("Z", "+00:00")) <= COOLDOWN and stage["status"] in {
                "success", "failure", "failed", "error", "canceled", "cancelled"}:
            return "recent_build"
    return "start"


def main():
    read_token = os.environ.get("JOURNAL_FALLBACK_READ_TOKEN", "")
    pages_token = os.environ.get("JOURNAL_FALLBACK_PAGES_TOKEN", "")
    account = os.environ.get("JOURNAL_FALLBACK_ACCOUNT_ID", "")
    if not read_token or not pages_token or not re.fullmatch(r"[a-f0-9]{32}", account):
        print("::notice::Independent journal fallback awaits its scoped secrets and account variable.")
        return
    now = datetime.now(timezone.utc)
    if near_primary(now):
        print("::notice::Primary journal clock is in its coordination window.")
        return
    path = f"https://api.cloudflare.com/client/v4/accounts/{account}/pages/projects/natalya-journal-prod/deployments"
    headers = {"Authorization": "Bearer " + pages_token}
    public = lambda part: request(ORIGIN + "/" + part + "?recovery=" + now.strftime("%Y%m%d%H%M"),
                                  {"Cache-Control": "no-cache"}, missing=True)
    state = lambda: github(JOURNAL, "state.json", read_token, "journal-state")
    deploys = lambda: json.loads(request(path + "?env=production&per_page=10", headers))["result"]
    first = state()
    marker = public("journal-release.txt")
    if not marker or marker.decode().strip() not in {first.get("confirmed"), first.get("pending")}:
        print("::warning::Journal origin does not match its saved checkpoint.")
        return
    release = marker.decode().strip()
    if not re.fullmatch(r"[a-f0-9]{64}", release):
        raise ValueError("Invalid origin release marker")
    published = confirmed_paths(public("journal-mirror.json"), release)
    directory = "pending" if release == first.get("pending") else "confirmed"
    registry = github(JOURNAL, directory + "/registry.json", read_token, "journal-state")
    legacy = github(JOURNAL, "journal/legacy.json", read_token)
    published_slots = registered_slots(registry, legacy, published)
    target = absent_release(now, lambda name, missing=False: github(MAX, name, read_token, missing=missing),
                            public, published, published_slots)
    if target is None and first.get("pending") is None:
        print("Confirmed origin has no missing eligible articles.")
        return
    decision = action(deploys(), datetime.now(timezone.utc))
    if decision != "start":
        print(f"::notice::Automatic journal fallback withheld: {decision}. Check origin after the build.")
        return
    if state() != first or public("journal-release.txt") != marker:
        print("Journal checkpoint changed during preflight.")
        return
    moment = datetime.now(timezone.utc)
    if near_primary(moment) or action(deploys(), moment) != "start":
        print("Journal clock or build changed during preflight.")
        return
    # run.py verifies a deployed pending release or rebuilds an unactivated one
    # from the matching confirmed checkpoint. The fallback never writes state.
    print("Recovering journal", target or "pending checkpoint")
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

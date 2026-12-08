"""Notify IndexNow about confirmed public journal articles."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha1, sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import subprocess
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree

HOST = "нутрициолог.online".encode("idna").decode("ascii")
SITE = "https://" + HOST
ENDPOINT = "https://yandex.com/indexnow"
MANIFEST = Path(".github/journal-migration-manifest.json")
STATE_REF = "refs/heads/indexnow-state"
RELEASE_ID = re.compile(r"[a-f0-9]{64}")
ARTICLE_PATH = re.compile(r"/articles/[a-z0-9]+(?:-[a-z0-9]+)*\.html")
KEY = re.compile(r"[a-f0-9]{32,64}")
NOINDEX = re.compile(r"\b(?:noindex|none)\b", re.I)
MAX_BATCH = 8
MAX_ATTEMPTS = 4
AMBIGUOUS_WAIT = timedelta(hours=12)


class Blocked(RuntimeError):
    """Public verification or persistent IndexNow configuration is unavailable."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def http(url, data=None, limit=1_000_000):
    request = Request(url, data=data, headers={
        "User-Agent": "NatalyaJournalPublisher/1.0 (CLOUD-002 HTTP verification)",
        "Cache-Control": "no-cache", "Accept-Encoding": "identity",
        **({"Content-Type": "application/json; charset=utf-8"} if data is not None else {}),
    })
    try:
        with build_opener(NoRedirect()).open(request, timeout=5) as response:
            body = response.read(limit + 1)
            if len(body) > limit:
                raise Blocked("Oversized public response")
            return response.status, response.headers, body
    except HTTPError as error:
        with error:
            return error.code, error.headers, b""


def url(value):
    try:
        parts = urlsplit(value)
        hostname = (parts.hostname or "").encode("idna").decode("ascii")
        if (parts.scheme == "https" and parts.netloc and hostname == HOST and
                parts.username is None and parts.port is None and not parts.query and
                not parts.fragment and ARTICLE_PATH.fullmatch(parts.path) and
                parts.path not in {"/articles/index.html", "/articles/search.html"} and
                not re.fullmatch(r"/articles/page-\d+\.html", parts.path)):
            return SITE + parts.path
    except (ValueError, UnicodeError):
        pass
    return None


class Article(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.canonicals, self.title, self.body, self.links = [], [], [], []
        self.date = self.cover = ""
        self.noindex = self.in_article = self.article_closed = self.in_title = False
        self.body_tag = ""
        self.body_depth = 0
        self.excluded_depth = 0

    def handle_starttag(self, tag, attrs):
        info = dict(attrs)
        if tag == "link" and "canonical" in (info.get("rel") or "").lower().split():
            self.canonicals.append(url(info.get("href") or ""))
        if tag == "meta":
            if info.get("name", "").lower() in {"robots", "yandex", "yandexbot", "bingbot", "googlebot"}:
                self.noindex |= bool(NOINDEX.search(info.get("content") or ""))
            if info.get("property") == "og:image":
                self.cover = info.get("content") or ""
        if tag == "article":
            self.in_article = True
        if tag == "h1" and not self.title:
            self.in_title = True
        if tag == "time" and not self.date and not self.article_closed:
            self.date = info.get("datetime") or ""
        if self.body_depth:
            if tag == self.body_tag:
                self.body_depth += 1
            if tag in {"script", "style", "template", "noscript"}:
                self.excluded_depth += 1
            if not self.excluded_depth and tag in {"p", "li", "br", "h2", "h3", "h4", "td", "th", "blockquote"}:
                self.body.append(" ")
            if not self.excluded_depth and tag == "a" and info.get("href"):
                self.links.append(info["href"])
        elif self.in_article and "essay" in (info.get("class") or "").split():
            self.body_tag, self.body_depth = tag, 1

    def handle_endtag(self, tag):
        if tag == self.body_tag and self.body_depth:
            self.body_depth -= 1
        if tag == "article":
            self.in_article = False
            self.article_closed = True
        if tag == "h1":
            self.in_title = False
        if self.excluded_depth and tag in {"script", "style", "template", "noscript"}:
            self.excluded_depth -= 1

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        if self.body_depth and not self.excluded_depth:
            self.body.append(data)


def fingerprint(body, address, now):
    try:
        article = Article()
        article.feed(body.decode("utf-8"))
        article.close()
        when = datetime.fromisoformat(article.date)
        if when.tzinfo is None and re.fullmatch(r"\d{4}-\d{2}-\d{2}", article.date):
            when = when.replace(tzinfo=timezone(timedelta(hours=5)))
        if when.tzinfo is None or when > now or article.noindex or article.canonicals != [address]:
            return None
    except (ValueError, UnicodeError, AttributeError):
        return None
    title, text = (" ".join("".join(part).split()) for part in (article.title, article.body))
    if not title or len(text) < 70 or re.search(
            r"\b404\b|страница не найдена|page not found|just a moment", title, re.I):
        return None
    try:
        links = [canonical_resource(address, link) for link in article.links]
        cover = canonical_resource(address, article.cover) if article.cover else ""
    except (ValueError, UnicodeError):
        return None
    return sha256(json.dumps([title, text, links, cover], ensure_ascii=False).encode()).hexdigest()


def canonical_resource(address, resource):
    absolute = urlsplit(urljoin(address, resource))
    host = absolute.hostname or ""
    if absolute.scheme == "https" and host.encode("idna").decode("ascii") == HOST:
        query = urlencode([(name, value) for name, value in parse_qsl(absolute.query, keep_blank_values=True)
                           if not name.lower().startswith("utm_")])
        return urlunsplit((absolute.scheme, HOST, absolute.path, query, absolute.fragment))
    return resource


def inventory(root, now):
    release = (root / "journal-release.txt").read_text().strip()
    manifest = json.loads((root / MANIFEST).read_bytes())
    if not RELEASE_ID.fullmatch(release) or manifest["release"] != release:
        raise Blocked("Checkout marker and mirror manifest differ")
    paths = {entry["path"]: entry["sha"] for entry in manifest["files"]}
    sitemap = ElementTree.parse(root / "sitemap.xml")
    addresses = {address for loc in sitemap.findall(".//{*}loc") if (address := url(loc.text or ""))}
    versions = {}
    for address in sorted(addresses):
        path = urlsplit(address).path[1:]
        if path not in paths:
            continue
        data = (root / path).read_bytes()
        if sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest() != paths[path]:
            raise Blocked("Journal article differs from the verified mirror manifest: " + path)
        stamp = fingerprint(data, address, now)
        if stamp:
            versions[address] = stamp
    if not versions:
        raise Blocked("No eligible journal corpus")
    return release, manifest.get("order"), versions


def published_marker(read, release):
    code, headers, body = read(SITE + "/journal-release.txt?indexnow=" + release, limit=128)
    if code != 200 or headers.get("cf-mitigated") or body.strip() != release.encode():
        raise Blocked("Public HTTPS release marker is stale or unavailable")


def verified_robots(read, release):
    code, headers, body = read(SITE + "/robots.txt?indexnow=" + release, limit=32_768)
    if code != 200 or headers.get("cf-mitigated"):
        raise Blocked("Cannot verify public robots.txt")
    lines = body.decode("utf-8").splitlines()
    # RobotFileParser does not implement all wildcard rules. Fail closed if
    # such a policy is added, and put specific rules before a catch-all.
    if any(re.match(r"^\s*(?:allow|disallow)\s*:[^#]*[$*]", line, re.I) for line in lines):
        raise Blocked("Wildcard robots.txt rules require review")
    robots = RobotFileParser()
    robots.parse(lines)
    for group in [*robots.entries, robots.default_entry]:
        if group is not None:
            group.rulelines.sort(key=lambda rule: len(rule.path), reverse=True)
    return robots


def visible(read, address, release, version, now, robots):
    if not all(robots.can_fetch(agent, address) for agent in ("*", "Yandex", "Bingbot")):
        return False
    try:
        code, headers, body = read(address + "?indexnow=" + release)
        return bool(code == 200 and not headers.get("cf-mitigated") and
                    headers.get("Content-Type", "").lower().startswith("text/html") and
                    not NOINDEX.search(headers.get("X-Robots-Tag", "")) and
                    fingerprint(body, address, now) == version)
    except (URLError, TimeoutError, OSError, Blocked):
        return False


def retry_after(value, now):
    if value:
        try:
            when = (now + timedelta(seconds=int(value)) if value.isdecimal()
                    else parsedate_to_datetime(value))
            if when and when.tzinfo:
                return max(when, now)
        except (ValueError, TypeError, OverflowError):
            pass
    return now


def release_chain(release, order):
    if order is None:
        return None
    if (not isinstance(order, dict) or order.get("release") != release
            or not isinstance(order.get("ancestors"), list)):
        raise Blocked("Invalid journal release order")
    chain = order["ancestors"]
    if (any(not isinstance(item, str) or not RELEASE_ID.fullmatch(item) for item in chain)
            or len(set(chain)) != len(chain) or release in chain):
        raise Blocked("Invalid journal release ancestry")
    return chain


def reconcile(release, order, versions, state, key, read, save, now):
    published_marker(read, release)
    key_url = SITE + "/" + key + ".txt"
    code, headers, body = read(key_url, limit=256)
    if code != 200 or headers.get("cf-mitigated") or body.strip() != key.encode():
        raise Blocked("IndexNow TXT key is not verified on the public HTTPS domain")
    chain = release_chain(release, order)
    if state is None:
        save({"version": 1, "release": release, "ancestors": chain, "pages": {
            address: {"seen": [version], "status": "baseline"} for address, version in versions.items()
        }})
        return f"baseline {len(versions)} URLs, 0 submitted"
    if state.get("version") != 1:
        raise Blocked("Unsupported IndexNow ledger version")
    old, old_chain = state["release"], state["ancestors"]
    if chain is None:
        raise Blocked("Waiting for ordered journal releases before automatic notifications")
    if release == old and chain != old_chain:
        raise Blocked("Public release ancestry changed under the same ID")
    if release != old and (old not in chain or (old_chain is not None and
            chain[:len(old_chain) + 1] != old_chain + [old])):
        raise Blocked("Stale or unrelated release; no notification")
    pages = state["pages"]
    before = json.dumps(state, sort_keys=True)
    state.update(release=release, ancestors=chain)
    for address, version in versions.items():
        row = pages.setdefault(address, {"seen": []})
        if version not in row["seen"] and row.get("pending") != version:
            pages[address] = {"seen": row["seen"], "pending": version,
                              "attempts": 0, "uncertain": False, "status": "pending", "due": now.isoformat()}
    # A missing URL never causes a notification or a deletion.
    ready = sorted((address for address, version in versions.items()
                    if pages[address].get("pending") == version and version not in pages[address]["seen"]
                    and pages[address]["status"] in {"pending", "unavailable", "temporary", "uncertain"}
                    and datetime.fromisoformat(pages[address]["due"]) <= now),
                   key=lambda a: (pages[a]["due"], a))[:MAX_BATCH]
    if state.get("blocked_key") == key:
        raise Blocked("IndexNow configuration previously rejected; see recovery instructions")
    if state.get("retry_not_before") and datetime.fromisoformat(state["retry_not_before"]) > now:
        ready = []
    if not ready:
        if json.dumps(state, sort_keys=True) != before:
            save(state)
        return "0 ready URLs"
    robots = verified_robots(read, release)
    with ThreadPoolExecutor(max_workers=4) as pool:
        checked = list(pool.map(lambda address: visible(read, address, release, versions[address], now, robots), ready))
    verified = [address for address, valid in zip(ready, checked) if valid]
    for address, valid in zip(ready, checked):
        if not valid:
            pages[address].update(status="unavailable", due=(now + timedelta(hours=1)).isoformat())
    if not verified:
        save(state)
        return f"0 verified URLs; {len(ready)} deferred"
    published_marker(read, release)
    # Durable write before the HTTP request. A lost response or failed final
    # state write is treated as ambiguous. Only one ambiguous retry is allowed.
    for address in verified:
        row = pages[address]
        row.update(attempts=row["attempts"] + 1, status="uncertain", verified_at=now.isoformat(),
                   due=(now + AMBIGUOUS_WAIT).isoformat())
        if row["uncertain"] or row["attempts"] >= MAX_ATTEMPTS:
            row["status"] = "exhausted"
        row["uncertain"] = True
    save(state)
    payload = json.dumps({"host": HOST, "key": key, "keyLocation": key_url,
                          "urlList": verified}).encode()
    try:
        code, headers, _ = read(ENDPOINT, data=payload, limit=4096)
    except (URLError, TimeoutError, OSError, Blocked):
        raise Blocked(f"Ambiguous POST for {len(verified)} URLs; ledger claim retained") from None
    for address in verified:
        row = pages[address]
        if code in {200, 202}:
            row["seen"].append(row.pop("pending"))
            row.update(status="accepted" if code == 200 else "received")
        elif code == 429 or 500 <= code <= 599:
            # 5xx can be returned after acceptance. Retain the ambiguity budget.
            if code == 429:
                row["uncertain"] = False
            if row["status"] != "exhausted":
                seconds = 3600 * (2 ** (row["attempts"] - 1))
                delay = AMBIGUOUS_WAIT if code >= 500 else timedelta(seconds=seconds)
                due = max(now + delay, retry_after(headers.get("Retry-After"), now))
                row.update(status="uncertain" if code >= 500 else "temporary", due=due.isoformat())
            if code == 429 or headers.get("Retry-After"):
                state["retry_not_before"] = max(now + timedelta(hours=1),
                    retry_after(headers.get("Retry-After"), now)).isoformat()
        else:
            row["status"] = "configuration"
            state["blocked_key"] = key
    save(state)
    if code not in {200, 202}:
        raise Blocked(f"IndexNow HTTP {code}; state retained")
    return f"IndexNow HTTP {code} for {len(verified)} URLs; {len(ready) - len(verified)} deferred"


class Ledger:
    def __init__(self, root):
        self.root = root
        fields = self.git("ls-remote", "--refs", "origin", STATE_REF).split()
        self.parent = fields[0] if fields else None
        if self.parent:
            self.git("fetch", "--no-tags", "origin", STATE_REF)
            if self.git("rev-parse", "FETCH_HEAD").strip() != self.parent:
                raise Blocked("SEO state changed concurrently")
        self.state = json.loads(self.git("show", self.parent + ":state.json")) if self.parent else None

    def git(self, *args, data=None):
        return subprocess.check_output(["git", "-C", str(self.root), *args], input=data, text=True)

    def save(self, state):
        blob = self.git("hash-object", "-w", "--stdin",
                        data=json.dumps(state, sort_keys=True, ensure_ascii=False) + "\n").strip()
        tree = self.git("mktree", data=f"100644 blob {blob}\tstate.json\n").strip()
        parent = ["-p", self.parent] if self.parent else []
        commit = self.git("-c", "user.name=Journal IndexNow", "-c",
                          "user.email=journal-indexnow@users.noreply.github.com",
                          "commit-tree", tree, *parent, "-m", "Record SEO notification state [skip ci]").strip()
        self.git("push", "origin", commit + ":" + STATE_REF)
        self.parent = commit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--apply", action="store_true", help="Persist state and notify only verified new versions")
    parser.add_argument("--sample", action="append", default=[], help="Dry-run public article URL (GET only)")
    args = parser.parse_args()
    if args.apply and args.sample:
        parser.error("--sample is for dry-run only")
    now = datetime.now(timezone.utc)
    release, order, versions = inventory(args.root, now)
    key_file = (args.root / ".github/indexnow-key-file").read_text().strip()
    key = key_file.removesuffix(".txt")
    if not KEY.fullmatch(key) or key_file != key + ".txt" or (
            args.root / key_file).read_bytes().strip() != key.encode():
        raise Blocked("Invalid or missing IndexNow key file")
    if not args.apply:
        print(f"Dry-run release {release}; baseline {len(versions)} URLs; 0 submitted")
        if args.sample:
            published_marker(http, release)
            robots = verified_robots(http, release)
            for sample in args.sample:
                address = url(sample)
                if address not in versions or not visible(http, address, release, versions[address], now, robots):
                    raise Blocked(f"Sample unavailable or outside current public release: {sample}")
                print(f"Verified public 200 and content: {address}")
        return
    ledger = Ledger(args.root)
    print(reconcile(release, order, versions, ledger.state, key, http, ledger.save, now))


if __name__ == "__main__":
    try:
        main()
    except (Blocked, OSError, subprocess.SubprocessError, ValueError, KeyError) as error:
        raise SystemExit("IndexNow: " + str(error))

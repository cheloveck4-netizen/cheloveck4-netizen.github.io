from collections import Counter
import copy
from datetime import datetime, timedelta, timezone
from hashlib import sha1
import json
from pathlib import Path
import tempfile
import subprocess
import unittest
from urllib.error import URLError

from indexnow_journal import (Blocked, ENDPOINT, HOST, Ledger, MANIFEST, SITE, fingerprint,
                              inventory, reconcile, url)

NOW = datetime(2026, 12, 8, 10, tzinfo=timezone.utc)
A, B, C = (x * 64 for x in "abc")
KEY = "abcdef12" * 6
ITEM = SITE + "/articles/new-article.html"
OTHER = SITE + "/articles/second.html"
CYRILLIC = "https://нутрициолог.online/articles/new-article.html"
TEXT = "Подтверждённое редакционное содержание для проверки устойчивого отпечатка статьи."
DATE = "2026-12-07T09:17:00+05:00"


def page(address=ITEM, body=TEXT, date=DATE, title="Проверка статьи", head="", wrapper=""):
    return (f'<head><link rel="canonical" href="{address}">{head}</head>'
            f'<h1>{title}</h1><article><time datetime="{date}"></time>'
            f'<div class="essay"><p>{body}</p></div></article>{wrapper}').encode()


def order(ident, *ancestors):
    return {"release": ident, "ancestors": list(ancestors)}


class Fixture:
    def __init__(self):
        self.release = A
        self.chain = order(A)
        self.pages = {}
        self.state = None
        self.commits, self.posts = [], []
        self.failure = None
        self.code, self.headers = 200, {}
        self.key = KEY.encode()
        self.marker = None
        self.robots = b"User-agent: *\nAllow: /\n"
        self.now = NOW

    def save(self, data):
        self.state = copy.deepcopy(data)
        self.commits.append(self.state)

    def read(self, address, data=None, limit=None):
        if address == ENDPOINT:
            self.posts.append(json.loads(data))
            if self.failure:
                raise self.failure
            return self.code, self.headers, b""
        path = address.split("?")[0]
        if path.endswith("journal-release.txt"):
            return 200, {}, (self.marker or self.release).encode()
        if path.endswith(".txt"):
            return 200, {}, self.robots if path.endswith("robots.txt") else self.key
        return self.pages.get(path, (404, {}, b""))

    def run(self, versions=None, save=None):
        if versions is None:
            versions = {address: fingerprint(body, address, self.now)
                        for address, (_, _, body) in self.pages.items()}
        return reconcile(self.release, self.chain, versions, copy.deepcopy(self.state), KEY,
                         self.read, save or self.save, self.now)

    def local(self, address=ITEM, body=None, code=200, **headers):
        body = body if body is not None else page(address)
        self.pages[address] = (code, {"Content-Type": "text/html", **headers}, body)

    def baseline(self):
        self.local(OTHER)
        self.run()
        self.release, self.chain = B, order(B, A)
        return self

    def pending(self):
        return self.state["pages"][ITEM]


class IndexNowTests(unittest.TestCase):
    def test_domain_normalization_and_excluded_routes(self):
        self.assertEqual(url(CYRILLIC), ITEM)
        self.assertEqual(url(ITEM), ITEM)
        for address in ("https://other.ru/articles/x.html", "https://user@нутрициолог.online/articles/x.html",
                        SITE + "/library/guides/a.html", SITE + "/roulette/recipes/x.html",
                        SITE + "/articles/index.html", SITE + "/articles/search.html",
                        SITE + "/articles/page-5.html", ITEM + "?p=1", ITEM + "#fragment",
                        SITE + "/articles/%2f.html"):
            with self.subTest(address=address):
                self.assertIsNone(url(address))

    def test_future_private_and_noindex_contents(self):
        for body in (page(date="2026-12-10T09:17:00+05:00"), page(address=OTHER),
                     page(head='<meta name="robots" content="noindex,follow">'),
                     page(head='<meta name="yandex" content="none">'),
                     page(title="Страница не найдена")):
            self.assertIsNone(fingerprint(body, ITEM, NOW))

    def test_content_changes_and_technical_html(self):
        first = fingerprint(page(), ITEM, NOW)
        self.assertEqual(first, fingerprint(page(CYRILLIC, body="  " + TEXT + "\n",
                                                      head="<style>css</style>", wrapper="<aside>archive</aside>"), ITEM, NOW))
        self.assertEqual(first, fingerprint(page(body="<strong>" + TEXT + "</strong>"), ITEM, NOW))
        self.assertNotEqual(first, fingerprint(page(body=TEXT + " Новые данные."), ITEM, NOW))

    def test_inventory_requires_manifest_sitemap_and_local_blob(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "articles").mkdir()
            (root / ".github").mkdir()
            file = root / "articles/new-article.html"
            data = page()
            file.write_bytes(data)
            (root / "journal-release.txt").write_text(A)
            (root / "sitemap.xml").write_text(f"<urlset><url><loc>{ITEM}</loc></url>"
                                              f"<url><loc>{CYRILLIC}</loc></url>"
                                              f"<url><loc>{OTHER}</loc></url></urlset>")
            digest = sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
            (root / MANIFEST).write_text(json.dumps({"release": A, "files": [
                {"path": "articles/new-article.html", "sha": digest}]}))
            self.assertEqual(set(inventory(root, NOW)[2]), {ITEM})
            file.write_text("changed outside mirror")
            with self.assertRaisesRegex(Blocked, "differs"):
                inventory(root, NOW)

    def test_first_run_baselines_archive_without_post_or_loop(self):
        f = Fixture()
        f.local()
        self.assertIn("baseline 1", f.run())
        self.assertIn("0 ready", f.run())
        self.assertEqual((len(f.commits), len(f.posts)), (1, 0))

    def test_new_and_changed_article_batches_and_idempotence(self):
        f = Fixture().baseline()
        f.local()
        f.local(OTHER, page(OTHER, body=TEXT + " Новое."))
        self.assertIn("HTTP 200 for 2", f.run())
        self.assertEqual(f.posts[0], {"host": HOST, "key": KEY, "keyLocation": SITE + "/" + KEY + ".txt",
                                      "urlList": [ITEM, OTHER]})
        f.run()
        self.assertEqual(len(f.posts), 1)
        self.assertEqual(f.pending()["status"], "accepted")

    def test_404_soft_404_noindex_challenge_stale_cache_and_robots(self):
        for body, code, headers, blocked_robots in (
                (page(), 404, {}, False), (page(title="404 Not Found"), 200, {}, False),
                (page(), 200, {"X-Robots-Tag": "noindex"}, False),
                (page(), 200, {"cf-mitigated": "challenge"}, False),
                (page(body=TEXT + " Старая копия."), 200, {}, False),
                (page(), 200, {}, True)):
            with self.subTest(code=code, headers=headers, robots=blocked_robots):
                f = Fixture().baseline()
                f.local(body=body, code=code, **headers)
                if blocked_robots:
                    f.robots = b"User-agent: *\nAllow: /\nDisallow: /articles/\n"
                self.assertIn("1 deferred", f.run({ITEM: fingerprint(page(), ITEM, NOW)}))
                self.assertEqual(f.pending()["status"], "unavailable")
                self.assertFalse(f.posts)
                f.local()
                f.robots = b"User-agent: *\nAllow: /\n"
                f.now += timedelta(hours=2)
                self.assertIn("HTTP 200 for 1", f.run())

    def test_missing_key_and_rejected_configuration(self):
        f = Fixture().baseline()
        f.local()
        f.key = b""
        with self.assertRaisesRegex(Blocked, "TXT key"):
            f.run()
        self.assertFalse(f.posts)
        for code in (400, 403, 422):
            with self.subTest(code=code):
                f = Fixture().baseline()
                f.local()
                f.code = code
                with self.assertRaisesRegex(Blocked, str(code)):
                    f.run()
                with self.assertRaisesRegex(Blocked, "previously rejected"):
                    f.run()
                self.assertEqual(len(f.posts), 1)

    def test_202_means_received_and_is_not_resubmitted(self):
        f = Fixture().baseline()
        f.local()
        f.code = 202
        self.assertIn("HTTP 202", f.run())
        self.assertEqual(f.pending()["status"], "received")
        f.run()
        self.assertEqual(len(f.posts), 1)

    def test_429_respects_retry_after_across_new_versions(self):
        f = Fixture().baseline()
        f.local()
        f.code, f.headers = 429, {"Retry-After": "10800"}
        with self.assertRaisesRegex(Blocked, "429"):
            f.run()
        f.local(OTHER, page(OTHER, body=TEXT + " Новая версия."))
        f.now += timedelta(hours=2)
        f.run()
        self.assertEqual(len(f.posts), 1)
        f.now += timedelta(hours=2)
        f.code = 200
        self.assertIn("HTTP 200 for 2", f.run())

    def test_5xx_and_timeouts_have_only_one_delayed_ambiguous_retry(self):
        for code, error in ((503, None), (200, TimeoutError()), (200, URLError("DNS"))):
            with self.subTest(code=code, error=error):
                f = Fixture().baseline()
                f.local()
                f.code, f.failure = code, error
                with self.assertRaises(Blocked):
                    f.run()
                self.assertEqual(f.pending()["status"], "uncertain")
                f.run()
                self.assertEqual(len(f.posts), 1)
                f.now += timedelta(hours=13)
                with self.assertRaises(Blocked):
                    f.run()
                self.assertEqual(f.pending()["status"], "exhausted")
                f.now += timedelta(days=2)
                f.run()
                self.assertEqual(len(f.posts), 2)

    def test_claim_conflict_prevents_post_and_failed_final_save_keeps_claim(self):
        f = Fixture().baseline()
        f.local()
        def conflict(_):
            raise Blocked("concurrent write")
        with self.assertRaisesRegex(Blocked, "concurrent"):
            f.run(save=conflict)
        self.assertFalse(f.posts)
        calls = Counter()
        def second_write_fails(state):
            calls.update(["save"])
            if calls["save"] == 2:
                raise Blocked("final save failed")
            f.save(state)
        with self.assertRaisesRegex(Blocked, "final save failed"):
            f.run(save=second_write_fails)
        self.assertEqual(f.pending()["status"], "uncertain")
        f.run()
        self.assertEqual(len(f.posts), 1)

    def test_state_git_compare_and_swap_with_two_independent_runners(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            def git(*args):
                subprocess.run(["git", *map(str, args)], check=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            remote = root / "state.git"
            git("init", "--bare", remote)
            for name in ("runner-a", "runner-b"):
                git("clone", remote, root / name)
            first, second = [Ledger(root / name) for name in ("runner-a", "runner-b")]
            first.save({"version": 1})
            with self.assertRaises(subprocess.CalledProcessError):
                second.save({"version": 2})
            self.assertEqual(Ledger(root / "runner-b").state, {"version": 1})

    def test_skipped_cron_rollbacks_and_superseded_versions(self):
        f = Fixture().baseline()
        f.local()
        f.release, f.chain, f.marker = C, order(C, A, B), A
        with self.assertRaisesRegex(Blocked, "stale"):
            f.run()
        self.assertFalse(f.posts)
        f.marker = None
        f.run()
        self.assertEqual(len(f.posts), 1)
        f.release, f.chain = B, order(B, A)
        with self.assertRaisesRegex(Blocked, "unrelated"):
            f.run()
        self.assertEqual(len(f.posts), 1)
        f.release, f.chain = C, order(C, A, B)
        f.run({OTHER: fingerprint(page(OTHER), OTHER, NOW)})
        self.assertEqual(len(f.posts), 1)

    def test_legacy_baseline_then_fail_closed_until_ordered(self):
        f = Fixture()
        f.chain = None
        f.local(OTHER)
        f.run()
        f.local()
        with self.assertRaisesRegex(Blocked, "Waiting for ordered"):
            f.run()
        f.release, f.chain = B, order(B, A)
        self.assertIn("HTTP 200 for 1", f.run())


if __name__ == "__main__":
    unittest.main()

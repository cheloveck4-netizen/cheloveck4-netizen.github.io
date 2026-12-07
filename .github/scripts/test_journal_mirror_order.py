import tempfile
import unittest
from pathlib import Path

from journal_mirror_sync import guard_local_roulette, guard_order, sha, validate


A, B, C = (char * 64 for char in 'abc')


def release(ident, *ancestors):
    return {'release': ident, 'order': {'release': ident, 'ancestors': list(ancestors),
                                       'created_at': '2026-12-07T04:30:00Z'}}


class JournalOrderTests(unittest.TestCase):
    def test_bootstrap_pinned_to_public_legacy_hash(self):
        guard_order({'release': A}, release(C, A, B))
        with self.assertRaises(RuntimeError):
            guard_order({'release': A}, {'release': B})

    def test_forward_repeat_and_skipped_releases(self):
        guard_order(release(B, A), release(C, A, B), expected=B)
        guard_order(release(B, A), release(B, A), expected=B)

    def test_no_rollback_divergence_or_missing_requested_release(self):
        for old, new, expected in (
                (release(B, A), release(A), ''),
                (release(B, A), release(C, B), ''),
                (release(B, A), {'release': B}, ''),
                (release(B, A), release(B, A), C)):
            with self.subTest(old=old, new=new), self.assertRaises(RuntimeError):
                guard_order(old, new, expected)

    def test_corrupt_ancestry_is_rejected(self):
        with self.assertRaises(ValueError):
            guard_order(release(B, A), release(C, A, B, C))
        with self.assertRaises(ValueError):
            guard_order(release(B, A), release(C, A, A, B))

    def test_independent_paths_are_never_mirror_owned(self):
        for path in ('library/private.html', 'media/pinterest/example.jpg', 'pinterest-recipes.xml'):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'Unsafe manifest'):
                validate({'release': A, 'files': [{'path': path, 'sha': 'a' * 40, 'size': 1}]})

    def test_public_roulette_changes_and_collisions_are_protected(self):
        name = 'roulette/r.html'
        old = {'files': [{'path': name, 'sha': sha(b'original')}]}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            local = root / name
            local.parent.mkdir()
            local.write_bytes(b'original')
            (root / 'roulette/local-only.svg').write_bytes(b'safe')
            guard_local_roulette(root, old, old)
            with self.assertRaises(RuntimeError):
                guard_local_roulette(root, old, {'files': []})
            with self.assertRaises(RuntimeError):
                guard_local_roulette(root, old, {'files': [*old['files'], {'path': 'roulette/local-only.svg'}]})
            local.write_bytes(b'local updates')
            with self.assertRaises(RuntimeError):
                guard_local_roulette(root, old, old)

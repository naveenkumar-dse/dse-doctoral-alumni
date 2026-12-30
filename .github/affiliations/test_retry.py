"""Offline tests for the affiliation scan's retry and request limits."""
import unittest
from collections import Counter
from unittest.mock import patch

import scan


def response(url, status):
    return dict(url=url, status=status, html='', pdf_text='', permanent=False)


class RetryTests(unittest.TestCase):
    def setUp(self):
        for name in ('sleep', 'fetch'):
            mock = patch.object(scan, name)
            setattr(self, name, mock.start())
            self.addCleanup(mock.stop)

    def test_recovery_is_one_observation(self):
        url = 'https://example.edu/profile'
        for status in ('timeout', 'network', 'http_408', 'http_500', 'http_502', 'http_503', 'http_504'):
            with self.subTest(status=status):
                cache = {}
                self.fetch.reset_mock()
                self.sleep.reset_mock()
                self.fetch.side_effect = [response(url, status), response(url, 'ok')]
                scan.load([url, url], cache)
                scan.load([url], cache)
                self.assertEqual([c.args for c in self.fetch.call_args_list], [(url,), (url,)])
                self.sleep.assert_called_once_with(2)
                self.assertEqual(list(cache), [url])
                self.assertEqual(cache[url][1]['status'], 'ok')

    def test_no_retry_on_denials_permanent_errors_or_unrecognised_status(self):
        statuses = ('ok', 'blocked', 'robots', 'http_401', 'http_403', 'http_404', 'http_410',
                    'http_429', 'unsupported', 'oversize', 'redirect', 'parse', 'pdf_disabled',
                    'pdf_unavailable', 'pdf_unreadable', 'unknown')
        urls = {f'https://host{i}.edu/person': s for i, s in enumerate(statuses)}
        unsafe = 'https://www.linkedin.com/in/example'
        self.fetch.side_effect = lambda url: response(url, urls[url])
        cache = {}
        scan.load([unsafe, *urls], cache)
        self.assertEqual(self.fetch.call_count, len(urls))
        self.assertEqual(cache[unsafe][1]['status'], 'blocked')
        self.sleep.assert_not_called()

    def test_retry_can_still_be_denied_by_the_reader(self):
        url = 'https://example.edu/profile'
        for stop in ('robots', 'blocked', 'http_403', 'http_404', 'http_429'):
            with self.subTest(stop=stop):
                cache = {}
                self.fetch.reset_mock()
                self.fetch.side_effect = [response(url, 'timeout'), response(url, stop)]
                scan.load([url], cache)
                self.assertEqual(cache[url][1]['status'], stop)
                self.assertEqual(self.fetch.call_count, 2)

    def test_one_retry_per_host_across_passes_and_none_on_rate_limited_host(self):
        a, b = 'https://example.edu/a', 'https://www.example.edu/b'
        c, d = 'https://other.edu/a', 'https://other.edu/b'
        self.fetch.side_effect = lambda url: response(url, 'http_429' if url == c else 'timeout')
        cache, retried = {}, set()
        scan.load([a, c], cache, retried)
        scan.load([a, b, c, d], cache, retried)
        counts = Counter(call.args[0] for call in self.fetch.call_args_list)
        self.assertEqual(counts, {a: 2, b: 1, c: 1, d: 1})
        self.assertEqual(cache[a][1]['status'], 'timeout')
        self.sleep.assert_called_once()

    def test_retry_budget_shared_by_both_batches(self):
        self.fetch.side_effect = lambda url: response(url, 'network')
        urls = [f'https://host{i}.edu/profile' for i in range(6)]
        cache, retried = {}, set()
        with patch.object(scan, '_MAX_RETRIES', 2):
            scan.load(urls[:1], cache, retried)
            scan.load(urls, cache, retried)
        self.assertEqual(len(cache), 6)
        self.assertEqual(self.fetch.call_count, 8)

    def test_retries_count_towards_request_ceiling(self):
        self.fetch.side_effect = lambda url: response(url, 'timeout')
        cache, retried = {}, set()
        with patch.object(scan, '_MAX_REQUESTS', 3):
            scan.load(['https://a.edu/', 'https://b.edu/'], cache, retried)
            with self.assertRaisesRegex(ValueError, 'Too many requests'):
                scan.load(['https://c.edu/'], cache, retried)
        self.assertEqual(self.fetch.call_count, 3)


if __name__ == '__main__':
    unittest.main()

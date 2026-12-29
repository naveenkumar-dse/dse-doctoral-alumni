"""Offline tests for the affiliation reader. DNS and HTTP are blocked by default."""
import socket
import subprocess
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
from unittest.mock import MagicMock, patch

import reader

_request = reader._request


def reply(code=200, data=b"page", mime="text/html", location=None):
    headers = Message()
    headers["Content-Type"] = mime
    if location:
        headers["Location"] = location
    return code, headers, data


URL = "https://alumni.example.edu/"
MISSING = reply(404, b"")


class ReaderTests(unittest.TestCase):
    def setUp(self):
        reader._hosts.clear()
        self.request = self.mock("_request")
        self.dns = self.mock("socket.getaddrinfo", side_effect=AssertionError("Unexpected DNS"))
        self.mock("_DELAY", 0.0)

    def mock(self, name, *args, **kwargs):
        p = patch("reader." + name, *args, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def test_gate(self):
        for url in ("http://sites.google.com/site/prof", "https://faculty.github.io",
                    "https://www.du.ac.in/?page=faculty"):
            self.assertTrue(reader.safe_url(url), url)
        for url in ("ftp://host.edu", "https://me@host.edu", "https://host.edu:443",
                    "https://linkedin.com/a", "https://web.archive.org/x", URL + "%0a",
                    "https://127.0.0.1", "https://[::1]", "https://localhost",
                    URL + "?access_token=1234", URL + "download%2ezip", URL + "x\\y"):
            self.assertFalse(reader.safe_url(url), url)
            self.assertEqual(reader.fetch(url)["status"], "blocked")
        self.request.assert_not_called()

    def test_public_addresses_only(self):
        self.assertTrue(reader._public("8.8.8.8"))
        self.assertTrue(reader._public("2606:4700:4700::1111"))
        for addr in ("0.0.0.0", "127.0.0.1", "10.0.0.1", "169.254.169.254", "100.64.0.1",
                     "192.0.2.1", "224.0.0.1", "::1", "::ffff:127.0.0.1", "fc00::1", "fe80::1"):
            self.assertFalse(reader._public(addr), addr)
        self.dns.side_effect = None
        self.dns.return_value = [(socket.AF_INET, 1, 6, "", ("8.8.8.8", 443)),
                                 (socket.AF_INET, 1, 6, "", ("192.168.1.1", 443))]
        sock = self.mock("socket.socket")
        with self.assertRaises(reader._Stop):
            reader._connect("host.edu", time.monotonic() + 2)
        sock.assert_not_called()
        self.dns.return_value.pop()
        tls = self.mock("_TLS")
        reader._connect("host.edu", time.monotonic() + 2)
        raw = sock.return_value.__enter__.return_value
        raw.connect.assert_called_once_with(("8.8.8.8", 443))
        tls.wrap_socket.assert_called_once_with(raw, server_hostname="host.edu")

    def test_cache_and_robots(self):
        self.request.side_effect = [reply(data=b"User-agent: *\nDisallow: /private\n"),
                                    reply(data=b"Hi"), reply()]
        self.assertEqual(reader.fetch(URL + "private")["status"], "robots")
        self.assertEqual(reader.fetch(URL)["html"], "Hi")
        self.assertFalse(reader.fetch(URL)["permanent"])
        self.assertEqual(self.request.call_count, 3)

    def test_host_delay(self):
        self.mock("_DELAY", 0.03)
        self.request.side_effect = [MISSING, reply(), reply()]
        start = time.monotonic()
        with ThreadPoolExecutor(max_workers=2) as pool:
            rows = list(pool.map(reader.fetch, [URL, URL]))
        self.assertGreaterEqual(time.monotonic() - start, 0.055)
        self.assertEqual([row["status"] for row in rows], ["ok", "ok"])
        self.assertEqual(self.request.call_count, 3)

    def test_redirects(self):
        other = "https://other.edu/profile"
        self.request.side_effect = [MISSING, reply(301, location="one"),
                                    reply(308, location=other), MISSING, reply(),
                                    reply(302, location=other), reply()]
        result = reader.fetch("http://alumni.example.edu#one")
        self.assertEqual(result["url"], other)
        self.assertTrue(result["permanent"])
        self.assertEqual(self.request.call_args_list[3].args[0], "https://other.edu/robots.txt")
        self.assertFalse(reader.fetch(URL)["permanent"])

    def test_redirect_rejected(self):
        self.request.side_effect = [MISSING, reply(302, location=URL),
                                    reply(301, location="http://example.edu/"),
                                    reply(302, location="https://127.0.0.1")]
        for reason in ("redirect", "redirect", "blocked"):
            self.assertEqual(reader.fetch(URL)["status"], reason)

    def test_pdf(self):
        self.request.side_effect = [MISSING, reply(data=b"%PDF-1.5", mime="application/pdf"),
                                    reply(data=b"%PDF-1.5", mime="application/pdf")]
        self.mock("shutil.which", return_value="/mock/pdftotext")

        def extract(*args, **kwargs):
            self.assertLessEqual(kwargs["timeout"], 3)
            kwargs["stdout"].write(b"CV")
            return MagicMock(returncode=0)
        run = self.mock("subprocess.run", side_effect=extract)
        result = reader.fetch(URL)
        self.assertEqual((result["html"], result["pdf_text"]), ("", "CV"))
        run.side_effect = subprocess.TimeoutExpired("tool", 1)
        self.assertEqual(reader.fetch(URL)["status"], "timeout")

    def test_timeout(self):
        self.mock("_TIMEOUT", 0.04)
        self.request.side_effect = lambda *args: time.sleep(0.3)
        self.assertEqual(reader.fetch(URL)["status"], "timeout")

    def test_transfer_limit(self):
        self.mock("_connect")
        response = self.mock("http.client.HTTPSConnection").return_value.getresponse.return_value
        response = response.__enter__.return_value
        response.status = 200
        response.headers = Message()
        response.read.return_value = b"12345"
        with self.assertRaisesRegex(reader._Stop, "oversize"):
            _request(URL, time.monotonic() + 2, 4)
        response.read.assert_called_once_with(5)


if __name__ == "__main__":
    unittest.main()

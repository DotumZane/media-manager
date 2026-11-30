"""Dark mode: generated stylesheets stay in sync and are served."""
import subprocess
import sys
import threading
import unittest
import urllib.request

from helpers import REPO, load_validator


class DarkModeTests(unittest.TestCase):
    def test_dark_stylesheets_are_up_to_date(self):
        result = subprocess.run([sys.executable, str(REPO / "tools" / "make_dark_css.py"), "--check"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_dark_rules_are_scoped_and_skip_the_sidebar(self):
        dark = (REPO / "web" / "dark.css").read_text()
        rules = [line for line in dark.splitlines() if "{" in line and not line.startswith(("/*", "@media"))]
        self.assertTrue(rules)
        for line in rules:
            self.assertTrue(line.strip().startswith('html[data-theme="dark"]'), line)
        self.assertNotIn(".sidebar", dark)
        self.assertIn("color-scheme: dark", dark)

    def test_pages_load_the_theme_before_drawing(self):
        for page, sheet in (("index.html", "/dark.css"), ("login.html", "/login-dark.css")):
            html = (REPO / "web" / page).read_text()
            self.assertIn('<script src="/theme.js"></script>', html, "no defer: must run before the first paint")
            self.assertLess(html.index("/theme.js"), html.index(sheet))

    def test_files_are_served(self):
        mm = load_validator(self)
        server = mm.ThreadingHTTPServer(("127.0.0.1", 0), mm.SetupHandler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"
        for path in ("/theme.js", "/login-dark.css"):  # needed on the sign-in page
            with urllib.request.urlopen(base + path, timeout=5) as response:
                self.assertEqual(response.status, 200, path)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(base + "/dark.css", timeout=5)
        self.assertEqual(caught.exception.code, 401, "the main page's styles need sign-in, like styles.css")


if __name__ == "__main__":
    unittest.main()

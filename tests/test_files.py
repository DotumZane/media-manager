"""Checks on the published files: Unraid template, CA profile, web assets."""
import re
import shutil
import subprocess
import unittest
import xml.etree.ElementTree as ET

from helpers import REPO


class FileTests(unittest.TestCase):
    def test_template_is_valid_and_complete(self):
        root = ET.parse(REPO / "templates" / "media-manager.xml").getroot()
        for tag in ("Name", "Repository", "Icon", "WebUI", "Overview", "Support", "TemplateURL", "Category", "Changes"):
            with self.subTest(tag=tag):
                self.assertTrue((root.findtext(tag) or "").strip(), f"<{tag}> is empty")
        self.assertTrue(root.findtext("Icon").endswith(".png"), "Unraid needs a PNG icon")
        targets = {c.get("Target"): c for c in root.findall("Config")}
        self.assertEqual(targets["/var/run/docker.sock"].get("Default"), "", "Docker socket must stay opt-in")
        self.assertEqual(targets["WEB_PASSWORD"].get("Mask"), "true")
        self.assertEqual(targets["PUID"].text, "99")
        self.assertEqual(targets["PGID"].text, "100")

    def test_changelog_has_newest_version_first(self):
        changes = ET.parse(REPO / "templates" / "media-manager.xml").getroot().findtext("Changes")
        versions = re.findall(r"### (\d+)\.(\d+)\.(\d+)", changes)
        self.assertTrue(versions)
        as_tuples = [tuple(map(int, v)) for v in versions]
        self.assertEqual(as_tuples, sorted(as_tuples, reverse=True))

    def test_ca_profile_is_valid(self):
        root = ET.parse(REPO / "ca_profile.xml").getroot()
        self.assertTrue(root.findtext("Profile").strip())
        self.assertTrue(root.findtext("Icon").endswith(".png"))

    def test_image_includes_what_the_server_serves(self):
        dockerfile = (REPO / "Dockerfile").read_text()
        for needed in ("COPY validator.py", "COPY web", "COPY icon.svg", "HEALTHCHECK"):
            with self.subTest(needed=needed):
                self.assertIn(needed, dockerfile)

    @unittest.skipUnless(shutil.which("node"), "Node.js not installed")
    def test_javascript_parses(self):
        for script in ("app.js", "login.js"):
            with self.subTest(script=script):
                result = subprocess.run(["node", "--check", str(REPO / "web" / script)],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()

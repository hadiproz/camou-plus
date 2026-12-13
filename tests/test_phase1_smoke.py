import json
import subprocess
from pathlib import Path

from camoucore.camoucat.pkgman import INSTALL_DIR
from camoucore.geolocation import GEOIP_DIR

from camou_plus import Camoucat, get_paths

ROOT = Path(__file__).resolve().parents[1]


def test_project_cache():
    cache = ROOT / ".cache"
    assert get_paths()["cache"] == cache
    for path in (INSTALL_DIR, GEOIP_DIR):
        assert cache in path.resolve().parents
        assert Path.home() / ".cache" not in path.resolve().parents


def test_headless_launch():
    with Camoucat(headless=True) as browser:
        page = browser.new_page()
        page.goto("data:text/html,<h1>camou-plus</h1>")
        assert page.locator("h1").text_content() == "camou-plus"
        assert page.evaluate("navigator.webdriver") is False
        assert page.evaluate("navigator.userAgent").strip()


def test_doctor_json():
    result = subprocess.run(
        [ROOT / "bin/camou", "doctor", "--json"],
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["ok"] is True
    assert report["data"]["browser_version"] == "159.0-beta.43"
    assert report["data"]["webdriver"] is False

"""Native card appearance checks with an isolated execution-home fixture."""

from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.request import urlopen

from card_fixture import complete

PRODUCT = Path(os.environ.get("FLIGHTCHECK_PRODUCT_ROOT", Path(__file__).resolve().parents[1])).resolve()


class OmarchyCardTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="flightcheck-appearance-")
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        self.palette = self.home / ".local/state/omarchy/current/theme/colors.toml"
        self.palette.parent.mkdir(parents=True)

    def module(self):
        spec = importlib.util.spec_from_file_location("fixture_appearance", PRODUCT / "status-card/appearance.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def write_palette(self, background, foreground, extra=""):
        self.palette.write_text(f'background = "{background}"\nforeground = "{foreground}"\n' + extra)

    @contextmanager
    def listener(self):
        task, candidate = "appearance-test", "candidate-test"
        status = self.home / "status.json"
        status.write_text(json.dumps({"mode": "flight", "task": task, "candidate": candidate, "title": "Appearance",
                                      **complete(candidate)}))
        assets = PRODUCT / "status-card"
        code = ("import sys; sys.path.insert(0,sys.argv[1]); import serve; "
                "sys.platform='linux'; sys.argv=[sys.argv[0],*sys.argv[2:]]; serve.main()")
        env = {**os.environ, "HOME": str(self.home)}
        server = subprocess.Popen(
            [sys.executable, "-B", "-c", code, str(assets), "--task-status", str(status), "--port", "0"],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            self.assertTrue(select.select([server.stdout], [], [], 5)[0], "Card listener did not start")
            line = server.stdout.readline().strip()
            self.assertTrue(line.startswith("FlightCheck status card at "), server.stderr.read() if server.poll() is not None else line)
            yield line.split()[-1], status
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)
            server.stdout.close()
            server.stderr.close()

    def endpoint(self, url):
        with urlopen(url, timeout=4) as response:
            return response.read().decode(), response.headers["Content-Security-Policy"]

    def test_first_paint_uses_execution_palette(self):
        self.write_palette("#112233", "#eeddcc", 'accent = "#f8b329"\nunknown = "fixture-private-color-sentinel"\n')
        with self.listener() as (route, snapshot):
            initial = snapshot.read_bytes()
            page, policy = self.endpoint(route)
            self.assertLess(page.index('href="appearance.css"'), page.index('src="/task.js"'))
            css, css_policy = self.endpoint(route + "appearance.css")
            payload, _ = self.endpoint(route + "status.json")
            self.assertIn("--canvas: #112233", css)
            status = json.loads(payload)
            self.assertEqual(status["card_appearance"]["colors"]["canvas"], "#112233")
            self.assertEqual(status["task"], "appearance-test")
            self.assertEqual(status["candidate"], "candidate-test")
            self.assertEqual(snapshot.read_bytes(), initial)
            self.assertEqual(policy, css_policy)
            self.assertIn("style-src 'self'", policy)
            for response in (page, css, payload):
                self.assertNotIn("fixture-private-color-sentinel", response)
                self.assertNotIn(str(self.palette), response)

    def test_palette_file_boundary(self):
        appearance = self.module()
        self.write_palette("#112233", "#eeddcc")
        with patch.object(appearance.sys, "platform", "linux"), patch.object(appearance.Path, "home", return_value=self.home):
            self.assertEqual(appearance.system_palette()["colors"]["canvas"], "#112233")
            self.palette.write_bytes(b" " * (appearance.MAX_PALETTE_BYTES + 1))
            self.assertIsNone(appearance.system_palette())
            self.palette.unlink()
            os.mkfifo(self.palette)
            self.assertIsNone(appearance.system_palette())
            self.palette.unlink()
            unrelated = self.home / "other.toml"
            unrelated.write_text('background = "#020304"\nforeground = "#ffffff"\n')
            self.palette.symlink_to(unrelated)
            self.assertIsNone(appearance.system_palette())
            self.palette.unlink()
            # A normally staged theme is a directory replaced by a rename.
            replacement = self.palette.parent.with_name("next-theme")
            replacement.mkdir()
            (replacement / "colors.toml").write_text(unrelated.read_text())
            self.palette.parent.rename(self.palette.parent.with_name("previous-theme"))
            replacement.rename(self.palette.parent)
            self.assertEqual(appearance.system_palette()["colors"]["canvas"], "#020304")

    def test_explicit_priority_and_live_switch(self):
        appearance = self.module()
        with patch.object(appearance.sys, "platform", "linux"), patch.object(appearance.Path, "home", return_value=self.home):
            self.write_palette("#112233", "#eeddcc")
            self.assertEqual(appearance.resolve_appearance("system")["colors"]["canvas"], "#112233")
            self.assertIsNone(appearance.resolve_appearance("default"))
            self.assertEqual(appearance.resolve_appearance("catppuccin-latte")["colors"]["canvas"], "#eff1f5")
            self.write_palette("#eee0dd", "#112233")
            self.assertEqual(appearance.resolve_appearance("system")["colors"]["canvas"], "#eee0dd")
            self.assertIsNone(appearance.resolve_appearance("default"))
            self.assertEqual(appearance.resolve_appearance("catppuccin-latte")["colors"]["canvas"], "#eff1f5")

    def test_bundled_palette_contrast_and_semantic_roles(self):
        appearance = self.module()
        values = appearance.bundled_palettes()
        self.assertEqual(len(values), 23)
        expected = {
            "tokyo-night", "catppuccin", "lumon", "ethereal", "everforest", "gruvbox", "miasma",
            "hackerman", "jade-horse", "kanagawa", "nord", "matte-black", "vantablack", "ristretto",
            "retro-82", "flexoki-light", "rose-pine", "catppuccin-latte", "white", "last-horizon",
            "lupine", "solitude", "starship",
        }
        self.assertEqual(values.keys(), expected)
        custom = {"background": "#383838", "foreground": "#383838", "accent": "#383838",
                  "lighter_background": "#eeeeee", "yellow": "#484838", "orange": "#484138",
                  "green": "#384838", "red": "#483838"}
        for theme, palette in {**values, "custom": custom}.items():
            with self.subTest(theme=theme):
                colors = appearance.project_palette(palette)["colors"]
                self.assertEqual(colors["canvas"], palette["background"])
                backgrounds = [appearance.luminance(colors[name]) for name in ("canvas", "panel", "raised")]
                for key, minimum in {"ink": 4.5, "muted": 4.5, "cyan": 4.5, "warn": 4.5, "good": 4.5, "attention": 4.5,
                                     "failed": 4.5, "frame": 3, "selection": 3}.items():
                    light = appearance.luminance(colors[key])
                    self.assertTrue(all(appearance.contrast(light, dark) >= minimum for dark in backgrounds), key)

    def test_invalid_missing_and_plain_arch_restore_default(self):
        with self.listener() as (route, _):
            status = lambda: json.loads(self.endpoint(route + "status.json")[0])
            self.assertIsNone(status()["card_appearance"])
            self.write_palette("#112233", "#eeddcc")
            self.assertEqual(status()["card_appearance"]["colors"]["canvas"], "#112233")
            self.write_palette("#112233; color:red", "#eeddcc")
            self.assertIsNone(status()["card_appearance"])
            self.write_palette("#eeeeee", "#112233")
            self.assertEqual(status()["card_appearance"]["colors"]["canvas"], "#eeeeee")
            self.palette.unlink()
            self.assertIsNone(status()["card_appearance"])
            self.assertEqual(self.endpoint(route + "appearance.css")[0], ":root { color-scheme: dark; }\n")
        self.write_palette("#112233", "#eeddcc")
        appearance = self.module()
        with patch.object(appearance.sys, "platform", "darwin"), patch.object(appearance.Path, "home", return_value=self.home):
            self.assertIsNone(appearance.system_palette())

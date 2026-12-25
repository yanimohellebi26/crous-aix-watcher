"""Tests hors ligne : ni appel au CROUS, ni e-mail. Lancer : python -m unittest discover tests"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import crous_watch as cw  # noqa: E402

AIX = cw.parse_bounds(cw.DEFAULT_BOUNDS)

# Extrait d'une vraie reponse de l'API (2026-12-22), reduit aux champs utilises.
LISTING = {
    "id": 227,
    "label": "Chambre confort 12,5",
    "area": {"min": 12.5, "max": 12.5},
    "occupationModes": [{"type": "alone", "rent": {"min": 28939, "max": 28939}}],
    "residence": {
        "label": "Cité Jules Mousseron",
        "address": "Rue du Chemin Vert 59300 AULNOY-LES-VALENCIENNES",
        "entity": {"name": "Lille", "id": 5},
    },
}


class FakeCrous:
    """Remplace urlopen : une page d'accueil et des logements par numero d'outil."""

    def __init__(self, home: str, listings: dict):
        self.home, self.listings, self.requests = home, listings, []

    def __call__(self, req, timeout=None):
        if req.data is None:
            return io.BytesIO(self.home.encode("utf-8"))
        body = json.loads(req.data)
        self.requests.append(body)
        items = self.listings[body["idTool"]]
        start = (body["page"] - 1) * body["pageSize"]
        payload = {"results": {"total": {"value": len(items)},
                               "items": items[start:start + body["pageSize"]]}}
        return io.BytesIO(json.dumps(payload).encode("utf-8"))


def menu(*tools: int) -> str:
    return "".join(f'<a href="/tools/{t}/search">x</a><a href="/tools/{t}/cart">y</a>' for t in tools)


class WatcherTest(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("TOOL_ID", None)
        out = redirect_stdout(io.StringIO())
        out.__enter__()
        self.addCleanup(out.__exit__, None, None, None)

    def site(self, home: str, listings: dict) -> FakeCrous:
        fake = FakeCrous(home, listings)
        patch = mock.patch.object(cw.urllib.request, "urlopen", fake)
        patch.start()
        self.addCleanup(patch.stop)
        return fake


class FetchTest(WatcherTest):
    def test_tool_number_follows_the_site(self):
        """Regression : l'outil 47, fige dans le code, ne renvoyait plus que 0 logement."""
        self.site(menu(48), {47: [], 48: [LISTING]})
        items = cw.fetch_listings(AIX, 500, ["alone"])
        self.assertEqual([i["url"] for i in items],
                         ["https://trouverunlogement.lescrous.fr/tools/48/accommodations/227"])

    def test_every_open_year_is_searched(self):
        self.site(menu(49, 48), {48: [LISTING], 49: [LISTING]})
        self.assertEqual(len({cw.item_id(i) for i in cw.fetch_listings(AIX, 500, [])}), 2)

    def test_tool_id_can_be_forced(self):
        os.environ["TOOL_ID"] = "50"
        self.site("", {50: [LISTING]})
        self.assertEqual(len(cw.fetch_listings(AIX, 500, [])), 1)

    def test_all_pages_are_read(self):
        fake = self.site(menu(48), {48: [{**LISTING, "id": n} for n in range(1, 193)]})
        self.assertEqual(len(cw.fetch_listings(AIX, 500, [])), 192)
        self.assertEqual([r["page"] for r in fake.requests], [1, 2])

    def test_price_is_sent_in_cents(self):
        fake = self.site(menu(48), {48: []})
        cw.fetch_listings(AIX, 450, ["alone"])
        self.assertEqual(fake.requests[0]["price"], {"max": 45000})
        self.assertEqual(fake.requests[0]["occupationModes"], ["alone"])

    def test_site_change_is_an_error_not_zero_listing(self):
        self.site("<html>maintenance</html>", {})
        with self.assertRaises(RuntimeError):
            cw.fetch_listings(AIX, 500, [])
        os.environ["TOOL_ID"] = "48"
        for payload in (b"[]", b'{"error": "x"}', b'{"results": {"items": []}}'):
            with self.subTest(payload), \
                    mock.patch.object(cw.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(payload)), \
                    self.assertRaises(RuntimeError):
                cw.fetch_listings(AIX, 500, [])


class AlertTest(WatcherTest):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "state.json"
        patch = mock.patch.object(cw, "send_email")
        self.send = patch.start()
        self.addCleanup(patch.stop)

    def check(self, dry_run: bool = False) -> int:
        return cw.check_once(AIX, 500, self.state, "Aix", dry_run, ["alone"])

    def test_one_email_per_new_listing(self):
        fake = self.site(menu(48), {48: [dict(LISTING)]})
        self.assertEqual((self.check(), self.check()), (1, 0))
        self.assertEqual(self.send.call_count, 1)
        fake.listings[48] = []
        self.assertEqual(self.check(), 0)
        fake.listings[48] = [dict(LISTING)]
        self.assertEqual(self.check(), 1, "un logement qui revient doit etre signale")

    def test_dry_run_does_not_swallow_the_alert(self):
        self.site(menu(48), {48: [dict(LISTING)]})
        self.check(dry_run=True)
        self.send.assert_not_called()
        self.assertEqual(self.check(), 1)
        self.send.assert_called_once()

    def test_failed_email_is_retried(self):
        self.site(menu(48), {48: [dict(LISTING)]})
        self.send.side_effect = OSError("smtp")
        with self.assertRaises(OSError):
            self.check()
        self.send.side_effect = None
        self.assertEqual(self.check(), 1)


class FormatTest(unittest.TestCase):
    def test_describe_real_listing(self):
        self.assertEqual(
            cw.describe(LISTING),
            "Chambre confort 12,5 | residence: Cité Jules Mousseron | Lille | 12.5 m² | 289 €/mois | "
            "Rue du Chemin Vert 59300 AULNOY-LES-VALENCIENNES")

    def test_invalid_bounds(self):
        with self.assertRaises(SystemExit):
            cw.parse_bounds("5.2,43.6")

    def test_email_content(self):
        env = {"GMAIL_USER": "a@example.com", "GMAIL_APP_PASSWORD": "x", "ALERT_TO": "b@example.com"}
        out = io.StringIO()
        with mock.patch.dict(os.environ, env), mock.patch.object(cw.smtplib, "SMTP_SSL") as smtp, \
                redirect_stdout(out):
            cw.send_email([{**LISTING, "url": "https://example.com/227"}], "Aix")
            cw.send_email([LISTING, LISTING], "Aix")
        one, two = (c.args[0] for c in smtp.return_value.__enter__.return_value.send_message.call_args_list)
        self.assertEqual(one["To"], "b@example.com")
        self.assertIn("https://example.com/227", one.get_content())
        self.assertIn("1 nouveau logement disponible à Aix !", one.get_content())
        self.assertIn("2 nouveaux logements disponibles à Aix !", two.get_content())
        self.assertNotIn("example.com", out.getvalue(), "pas d'adresse dans les journaux publics")


if __name__ == "__main__":
    unittest.main()

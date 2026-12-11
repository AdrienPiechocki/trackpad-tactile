import os
import tempfile
import unittest
from unittest import mock

from evdev import AbsInfo, InputEvent, ecodes as e

from trackpad_tactile import (
    PLEIN_ECRAN,
    RETRAIT_BORD,
    SORTIE_MAX,
    Traducteur,
    enregistrer_zone,
    lire_zone,
    prendre_verrou,
    zone_depuis_selection,
)

MINI = round(RETRAIT_BORD * SORTIE_MAX)
MAXI = round((1 - RETRAIT_BORD) * SORTIE_MAX)


class Sortie:
    def __init__(self):
        self.ev = []

    def write(self, *a):
        self.ev.append(a)

    def syn(self):
        pass

    def dernier(self, code):
        return [v for _, c, v in self.ev if c == code][-1]

    def boutons(self):
        return [(c, v) for t, c, v in self.ev if t == e.EV_KEY]


class TestTraducteur(unittest.TestCase):
    def setUp(self):
        self.s = Sortie()
        info = AbsInfo(0, 0, 1000, 0, 0, 0)
        self.t = Traducteur(self.s, info, info, marge=0)

    def trame(self, quand, *evs):
        for type_, code, val in (*evs, (e.EV_SYN, e.SYN_REPORT, 0)):
            self.t.traiter(InputEvent(0, 0, type_, code, val), quand)

    def poser(self, quand, x, y, slot=0):
        self.trame(
            quand,
            (e.EV_ABS, e.ABS_MT_SLOT, slot),
            (e.EV_ABS, e.ABS_MT_TRACKING_ID, slot + 1),
            (e.EV_ABS, e.ABS_MT_POSITION_X, x),
            (e.EV_ABS, e.ABS_MT_POSITION_Y, y),
        )

    def lever(self, quand, slot=0):
        self.trame(
            quand,
            (e.EV_ABS, e.ABS_MT_SLOT, slot),
            (e.EV_ABS, e.ABS_MT_TRACKING_ID, -1),
        )

    def test_bas_gauche(self):
        self.poser(0, 0, 1000)
        self.assertEqual(self.s.dernier(e.ABS_X), MINI)
        self.assertEqual(self.s.dernier(e.ABS_Y), MAXI)

    def test_n_atteint_jamais_les_bords(self):
        self.poser(0, 0, 0)
        self.trame(0.1, (e.EV_ABS, e.ABS_MT_POSITION_X, 1000), (e.EV_ABS, e.ABS_MT_POSITION_Y, 1000))
        valeurs = [v for t, _, v in self.s.ev if t == e.EV_ABS]
        # à 1 près : le décalage qui force la mise à jour au premier contact
        self.assertGreaterEqual(min(valeurs), MINI - 1)
        self.assertLessEqual(max(valeurs), MAXI + 1)

    def test_marge(self):
        self.t.marge = 0.1
        self.poser(0, 50, 900)
        self.assertEqual(self.s.dernier(e.ABS_X), MINI)
        self.assertEqual(self.s.dernier(e.ABS_Y), MAXI)

    def test_tap_clic_gauche(self):
        self.poser(0, 500, 500)
        self.lever(0.1)
        self.assertEqual(self.s.boutons(), [(e.BTN_LEFT, 1), (e.BTN_LEFT, 0)])

    def test_tap_maintient_le_bouton(self):
        self.poser(0, 500, 500)
        appuis = []
        with mock.patch("time.sleep", lambda _: appuis.append(self.s.boutons())):
            self.lever(0.1)
        # Pendant l'attente, le bouton est enfoncé et pas encore relâché.
        self.assertEqual(appuis, [[(e.BTN_LEFT, 1)]])

    def test_tap_puis_glisser_maintient_le_clic(self):
        self.poser(0, 500, 500)
        self.lever(0.1)
        self.s.ev.clear()
        self.poser(0.2, 510, 500)
        self.trame(0.6, (e.EV_ABS, e.ABS_MT_POSITION_X, 900))
        self.assertEqual(self.s.boutons(), [(e.BTN_LEFT, 1)])
        self.lever(1)
        self.assertEqual(self.s.boutons(), [(e.BTN_LEFT, 1), (e.BTN_LEFT, 0)])

    def test_double_tap_deux_clics(self):
        self.poser(0, 500, 500)
        self.lever(0.1)
        self.poser(0.2, 500, 500)
        self.lever(0.3)
        self.assertEqual(self.s.boutons(), [(e.BTN_LEFT, 1), (e.BTN_LEFT, 0)] * 2)

    def test_pas_de_glisser_si_trop_tard_ou_trop_loin(self):
        for quand, x in ((1, 500), (0.2, 900)):
            self.setUp()
            self.poser(0, 500, 500)
            self.lever(0.1)
            self.s.ev.clear()
            self.poser(quand, x, 500)
            self.assertEqual(self.s.boutons(), [])

    def test_tap_deux_doigts_clic_droit(self):
        self.poser(0, 500, 500)
        self.poser(0.01, 700, 500, slot=1)
        self.lever(0.08, slot=0)
        self.lever(0.09, slot=1)
        self.assertEqual(self.s.boutons(), [(e.BTN_RIGHT, 1), (e.BTN_RIGHT, 0)])

    def test_appui_long_ou_glisse_sans_clic(self):
        self.poser(0, 500, 500)
        self.lever(1)
        self.poser(2, 100, 100)
        self.trame(2.05, (e.EV_ABS, e.ABS_MT_POSITION_X, 600))
        self.lever(2.1)
        self.assertEqual(self.s.boutons(), [])

    def test_clic_physique(self):
        self.poser(0, 500, 500)
        self.trame(0.05, (e.EV_KEY, e.BTN_LEFT, 1))
        self.trame(0.08, (e.EV_KEY, e.BTN_LEFT, 0))
        self.lever(0.1)
        self.assertEqual(self.s.boutons(), [(e.BTN_LEFT, 1), (e.BTN_LEFT, 0)])

    def test_second_doigt_ne_deplace_pas(self):
        self.poser(0, 200, 200)
        self.poser(0.01, 900, 900, slot=1)
        x = self.s.dernier(e.ABS_X)
        self.lever(0.5, slot=0)
        self.trame(0.6, (e.EV_ABS, e.ABS_MT_SLOT, 1), (e.EV_ABS, e.ABS_MT_POSITION_X, 100))
        self.assertEqual(self.s.dernier(e.ABS_X), x)


class TestZone(unittest.TestCase):
    def setUp(self):
        self.s = Sortie()
        info = AbsInfo(0, 0, 1000, 0, 0, 0)
        self.t = Traducteur(self.s, info, info, marge=0)

    def test_pave_entier_dans_la_zone(self):
        self.t.zone = (0.25, 0.5, 0.75, 1.0)
        for code, val in (
            (e.ABS_MT_TRACKING_ID, 1),
            (e.ABS_MT_POSITION_X, 0),
            (e.ABS_MT_POSITION_Y, 0),
        ):
            self.t.traiter(InputEvent(0, 0, e.EV_ABS, code, val), 0)
        self.t.traiter(InputEvent(0, 0, e.EV_SYN, e.SYN_REPORT, 0), 0)
        self.assertEqual(self.s.dernier(e.ABS_X), round(0.25 * SORTIE_MAX))
        self.assertEqual(self.s.dernier(e.ABS_Y), round(0.5 * SORTIE_MAX))

    # Extrait de wayland-info : deux écrans côte à côte, loin de l'origine.
    INFOS = """
        name: 'A'
        logical_x: 101920, logical_y: 0
        logical_width: 1920, logical_height: 1080
        name: 'B'
        logical_x: 103840, logical_y: 0
        logical_width: 1000, logical_height: 500
    """

    def test_selection_relative_a_son_ecran(self):
        self.assertEqual(
            zone_depuis_selection("102400 270 960 540\n", self.INFOS),
            (0.25, 0.25, 0.75, 0.75),
        )
        self.assertEqual(
            zone_depuis_selection("103840 0 500 500", self.INFOS),
            (0.0, 0.0, 0.5, 1.0),
        )

    def test_selection_hors_ecran(self):
        with self.assertRaises(ValueError):
            zone_depuis_selection("0 0 10 10", self.INFOS)

    def test_enregistrement(self):
        with tempfile.TemporaryDirectory() as dossier:
            chemin = os.path.join(dossier, "sous-dossier", "zone.json")
            self.assertEqual(lire_zone(chemin), PLEIN_ECRAN)
            enregistrer_zone(chemin, (0.1, 0.2, 0.3, 0.4))
            self.assertEqual(lire_zone(chemin), (0.1, 0.2, 0.3, 0.4))
            with open(chemin, "w") as fichier:
                fichier.write("n'importe quoi")
            self.assertEqual(lire_zone(chemin), PLEIN_ECRAN)


class TestVerrou(unittest.TestCase):
    def test_une_seule_instance(self):
        with tempfile.TemporaryDirectory() as dossier:
            chemin = os.path.join(dossier, "verrou")
            premier, _ = prendre_verrou(chemin)
            self.assertEqual(prendre_verrou(chemin), (None, os.getpid()))
            premier.close()
            second, pid = prendre_verrou(chemin)
            self.assertIsNone(pid)
            second.close()


if __name__ == "__main__":
    unittest.main()

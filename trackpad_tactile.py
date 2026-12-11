#!/usr/bin/env python3
"""Utilise le pavé tactile en mode absolu, comme un écran tactile sans écran.

Le pavé est capturé (le compositeur ne le voit plus) et ses positions sont
renvoyées par un pointeur virtuel absolu créé via uinput.
"""

import argparse
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time

import evdev
from evdev import AbsInfo, ecodes as e

SORTIE_MAX = 65535
# Le curseur s'arrête à quelques pixels des bords (0,2 % de l'écran) : les
# toucher ferait passer le pointeur sur l'écran voisin.
RETRAIT_BORD = 0.002
TAP_DUREE_MAX = 0.2  # secondes
TAP_DEPLACEMENT_MAX = 0.03  # fraction de la surface
# Un compositeur qui relève les boutons une fois par image (CyberRealm) ne voit
# pas un clic relâché aussitôt enfoncé.
TAP_APPUI = 0.05  # secondes
# Tap-glisser : reposer le doigt aussitôt, près du tap, maintient le clic.
GLISSER_DELAI_MAX = 0.3  # secondes
GLISSER_DISTANCE_MAX = 0.1  # fraction de la surface
BOUTONS = {1: e.BTN_LEFT, 2: e.BTN_RIGHT, 3: e.BTN_MIDDLE}
# Zones : (gauche, haut, droite, bas), en fractions de l'écran.
PLEIN_ECRAN = (0.0, 0.0, 1.0, 1.0)
ZONE_COTE_MIN = 0.05


def journaliser(message):
    """Garde une trace : un raccourci n'a pas de terminal où lire les messages."""
    dossier = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    try:
        with open(os.path.join(dossier, "trackpad-tactile.log"), "a") as fichier:
            fichier.write(f"{time.strftime('%H:%M:%S')} [{os.getpid()}] {message}\n")
    except OSError:
        pass  # le journal ne doit pas empêcher le mode tactile de marcher


def notifier(message):
    """Affiche le message, y compris quand le script est lancé par un raccourci."""
    print(message, flush=True)
    journaliser(message)
    try:
        subprocess.Popen(["notify-send", "-t", "2000", "Pavé tactile", message])
    except OSError:
        pass  # pas de notify-send : le message dans le terminal suffit


def chemin_verrou():
    dossier = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    return os.path.join(dossier, "trackpad-tactile.pid")


def prendre_verrou(chemin):
    """Renvoie (fichier verrouillé, None), ou (None, pid de l'instance active)."""
    fichier = open(chemin, "a+")
    try:
        fcntl.flock(fichier, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fichier.seek(0)
        pid = int(fichier.read())
        fichier.close()
        return None, pid
    fichier.truncate(0)
    fichier.write(str(os.getpid()))
    fichier.flush()
    return fichier, None


def remplacer_instance(chemin, pid, delai=2):
    """Arrête l'instance active et renvoie le verrou qu'elle libère."""
    os.kill(pid, signal.SIGTERM)
    limite = time.monotonic() + delai
    while time.monotonic() < limite:
        time.sleep(0.05)
        verrou, _ = prendre_verrou(chemin)
        if verrou is not None:
            return verrou
    sys.exit(f"Le processus {pid} ne s'arrête pas.")


def chemin_zone():
    dossier = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(dossier, "trackpad-tactile", "zone.json")


def lire_zone(chemin):
    """Zone enregistrée, ou tout l'écran s'il n'y en a pas (ou si elle est illisible)."""
    try:
        with open(chemin) as fichier:
            gauche, haut, droite, bas = map(float, json.load(fichier))
    except (OSError, ValueError, TypeError):
        return PLEIN_ECRAN
    if not (0 <= gauche < droite <= 1 and 0 <= haut < bas <= 1):
        return PLEIN_ECRAN
    return gauche, haut, droite, bas


def enregistrer_zone(chemin, zone):
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "w") as fichier:
        json.dump(zone, fichier)


def zone_depuis_selection(selection, infos_wayland):
    """Convertit le « x y largeur hauteur » de slurp en fractions de son écran."""
    x, y, largeur, hauteur = map(int, selection.split())
    ecrans = re.findall(
        r"logical_x: (-?\d+), logical_y: (-?\d+)\s+logical_width: (\d+), logical_height: (\d+)",
        infos_wayland,
    )
    cx, cy = x + largeur / 2, y + hauteur / 2
    for ecran in ecrans:
        ex, ey, el, eh = map(int, ecran)
        if ex <= cx < ex + el and ey <= cy < ey + eh:
            return (
                max((x - ex) / el, 0.0),
                max((y - ey) / eh, 0.0),
                min((x + largeur - ex) / el, 1.0),
                min((y + hauteur - ey) / eh, 1.0),
            )
    raise ValueError("écran de la sélection introuvable")


def definir_zone(chemin):
    """Fait tracer la zone à la souris et l'enregistre. En cas d'échec, rien ne change."""
    notifier("Trace la zone à la souris (Échap pour annuler)")
    try:
        # slurp lirait des rectangles prédéfinis sur une entrée qui n'est pas un terminal.
        selection = subprocess.run(
            ["slurp", "-f", "%x %y %w %h"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
        )
        if selection.returncode != 0:
            notifier(f"Zone inchangée : {selection.stderr.strip() or 'sélection annulée'}")
            return
        infos = subprocess.run(["wayland-info"], capture_output=True, text=True, check=True)
        zone = zone_depuis_selection(selection.stdout, infos.stdout)
    except (OSError, subprocess.CalledProcessError, ValueError) as erreur:
        notifier(f"Zone inchangée : {erreur}")
        return
    gauche, haut, droite, bas = zone
    if min(droite - gauche, bas - haut) < ZONE_COTE_MIN:
        notifier("Zone inchangée : sélection trop petite")
        return
    enregistrer_zone(chemin, zone)
    notifier("Zone enregistrée")


def est_un_pave(dev):
    caps = dev.capabilities(absinfo=False)
    return (
        e.INPUT_PROP_POINTER in dev.input_props()
        and e.ABS_MT_POSITION_X in caps.get(e.EV_ABS, [])
        and e.BTN_TOOL_FINGER in caps.get(e.EV_KEY, [])
    )


def trouver_pave(chemin=None):
    if chemin:
        return evdev.InputDevice(chemin)
    # list_devices() ne renvoie que les périphériques lisibles.
    for c in evdev.list_devices():
        dev = evdev.InputDevice(c)
        if est_un_pave(dev):
            return dev
        dev.close()
    sys.exit(
        "Aucun pavé tactile accessible. Lance avec sudo, "
        "ou installe la règle udev (voir README.md)."
    )


def creer_pointeur():
    axe = AbsInfo(value=0, min=0, max=SORTIE_MAX, fuzz=0, flat=0, resolution=0)
    return evdev.UInput(
        {
            e.EV_KEY: list(BOUTONS.values()),
            e.EV_ABS: [(e.ABS_X, axe), (e.ABS_Y, axe)],
        },
        name="trackpad-tactile",
    )


class Traducteur:
    """Convertit les événements multitouch du pavé en pointeur absolu."""

    def __init__(self, sortie, info_x, info_y, marge=0.03, tap=True, zone=PLEIN_ECRAN):
        self.sortie = sortie
        self.info_x = info_x
        self.info_y = info_y
        self.marge = marge
        self.tap = tap
        self.zone = zone
        self.slot = 0
        self.doigts = set()  # slots actuellement touchés
        # Le noyau ne renvoie pas une coordonnée identique à la précédente
        # du même slot : on les mémorise d'un contact à l'autre.
        self.positions = {}  # slot -> {code d'axe: valeur}
        self.principal = None  # slot du doigt qui pilote le curseur
        self.nouveau_contact = False
        self.bouton_enfonce = None
        self.dernier_tap = None  # (instant, position) du dernier tap à un doigt
        self.glisser = False  # clic maintenu par un tap-glisser
        self._oublier_geste()

    def _oublier_geste(self):
        self.debut = None
        self.origine = None
        self.max_doigts = 0
        self.tap_possible = True

    def _normaliser(self, valeur, info):
        """Position brute -> 0..1, les bords (marge) étant ramenés aux extrémités."""
        t = (valeur - info.min) / (info.max - info.min)
        t = (t - self.marge) / (1 - 2 * self.marge)
        return min(max(t, 0), 1)

    def _vers_ecran(self, t, debut, fin):
        """Position 0..1 sur le pavé -> position à l'écran, dans la zone."""
        v = debut + t * (fin - debut)
        return min(max(v, RETRAIT_BORD), 1 - RETRAIT_BORD)

    def _deplacer(self, x, y, forcer):
        sx, sy = round(x * SORTIE_MAX), round(y * SORTIE_MAX)
        if forcer:
            # Le noyau ignore une valeur absolue inchangée : sans ce petit
            # décalage, retoucher le même point après avoir bougé la souris
            # ne ramènerait pas le curseur.
            self.sortie.write(e.EV_ABS, e.ABS_X, sx ^ 1)
            self.sortie.write(e.EV_ABS, e.ABS_Y, sy ^ 1)
            self.sortie.syn()
        self.sortie.write(e.EV_ABS, e.ABS_X, sx)
        self.sortie.write(e.EV_ABS, e.ABS_Y, sy)
        self.sortie.syn()

    def _bouton(self, code, valeur):
        self.sortie.write(e.EV_KEY, code, valeur)
        self.sortie.syn()

    def traiter(self, ev, maintenant):
        if ev.type == e.EV_ABS:
            if ev.code == e.ABS_MT_SLOT:
                self.slot = ev.value
            elif ev.code == e.ABS_MT_TRACKING_ID:
                if ev.value == -1:
                    self.doigts.discard(self.slot)
                    if self.principal == self.slot:
                        self.principal = None
                else:
                    if not self.doigts:
                        self._oublier_geste()
                        self.debut = maintenant
                        self.principal = self.slot
                        self.nouveau_contact = True
                    self.doigts.add(self.slot)
                    self.max_doigts = max(self.max_doigts, len(self.doigts))
            elif ev.code in (e.ABS_MT_POSITION_X, e.ABS_MT_POSITION_Y):
                self.positions.setdefault(self.slot, {})[ev.code] = ev.value
        elif ev.type == e.EV_KEY and ev.code == e.BTN_LEFT:
            self._clic_physique(ev.value)
        elif ev.type == e.EV_SYN and ev.code == e.SYN_REPORT:
            self._fin_de_trame(maintenant)

    def _clic_physique(self, valeur):
        self.tap_possible = False
        if valeur == 1:
            # 1 doigt = clic gauche, 2 = droit, 3 = milieu
            n = min(max(len(self.doigts), 1), 3)
            self.bouton_enfonce = BOUTONS[n]
            self._bouton(self.bouton_enfonce, 1)
        elif valeur == 0 and self.bouton_enfonce is not None:
            self._bouton(self.bouton_enfonce, 0)
            self.bouton_enfonce = None

    def _fin_de_trame(self, maintenant):
        if self.principal is not None:
            pos = self.positions.get(self.principal, {})
            if e.ABS_MT_POSITION_X in pos and e.ABS_MT_POSITION_Y in pos:
                x = self._normaliser(pos[e.ABS_MT_POSITION_X], self.info_x)
                y = self._normaliser(pos[e.ABS_MT_POSITION_Y], self.info_y)
                debut_glisser = False
                if self.origine is None:
                    self.origine = (x, y)
                    debut_glisser = self._suit_un_tap(x, y)
                elif max(abs(x - self.origine[0]), abs(y - self.origine[1])) > TAP_DEPLACEMENT_MAX:
                    self.tap_possible = False
                gauche, haut, droite, bas = self.zone
                self._deplacer(
                    self._vers_ecran(x, gauche, droite),
                    self._vers_ecran(y, haut, bas),
                    self.nouveau_contact,
                )
                self.nouveau_contact = False
                if debut_glisser:  # après le déplacement : on clique au bon endroit
                    self.glisser = True
                    self._bouton(e.BTN_LEFT, 1)

        if not self.doigts and self.debut is not None:
            self._fin_de_geste(maintenant)
            self._oublier_geste()

    def _suit_un_tap(self, x, y):
        """Vrai si ce contact commence juste après un tap, au même endroit."""
        if self.dernier_tap is None:
            return False
        instant, (tx, ty) = self.dernier_tap
        return (
            self.debut - instant <= GLISSER_DELAI_MAX
            and max(abs(x - tx), abs(y - ty)) <= GLISSER_DISTANCE_MAX
        )

    def _fin_de_geste(self, maintenant):
        self.dernier_tap = None
        if self.glisser:
            # Sans déplacement, c'est le second clic d'un double-tap.
            if maintenant - self.debut < TAP_APPUI:
                time.sleep(TAP_APPUI)
            self._bouton(e.BTN_LEFT, 0)
            self.glisser = False
        elif self.tap and self.tap_possible and maintenant - self.debut <= TAP_DUREE_MAX:
            code = BOUTONS[min(self.max_doigts, 3)]
            self._bouton(code, 1)
            time.sleep(TAP_APPUI)
            self._bouton(code, 0)
            if code == e.BTN_LEFT and self.origine is not None:
                self.dernier_tap = (maintenant, self.origine)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--device", help="ex. /dev/input/event8 (détecté sinon)")
    parser.add_argument(
        "--marge",
        type=float,
        default=3,
        help="bordure du pavé, en %%, qui correspond déjà au bord de l'écran (défaut : 3)",
    )
    parser.add_argument("--sans-tap", action="store_true", help="désactive le tap pour cliquer")
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--basculer",
        action="store_true",
        help="arrête le mode tactile s'il tourne, le démarre sinon (pour un raccourci)",
    )
    action.add_argument(
        "--definir-zone",
        action="store_true",
        help="choisit la zone de l'écran couverte par le pavé, puis démarre",
    )
    action.add_argument(
        "--plein-ecran",
        action="store_true",
        help="oublie la zone : le pavé couvre de nouveau tout l'écran, puis démarre",
    )
    args = parser.parse_args()
    if not 0 <= args.marge < 40:
        parser.error("--marge doit être entre 0 et 40")

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    # Le verrou tombe tout seul à la fin du processus, même en cas de plantage.
    verrou, pid_actif = prendre_verrou(chemin_verrou())
    if verrou is None:
        if args.basculer:
            os.kill(pid_actif, signal.SIGTERM)
            notifier("Mode tactile désactivé")
            return
        if not (args.definir_zone or args.plein_ecran):
            sys.exit(f"Le mode tactile tourne déjà (processus {pid_actif}).")
        verrou = remplacer_instance(chemin_verrou(), pid_actif)

    if args.plein_ecran:
        try:
            os.remove(chemin_zone())
        except FileNotFoundError:
            pass
    elif args.definir_zone:
        # Avant de capturer le pavé, qui peut ainsi servir à tracer lui aussi.
        definir_zone(chemin_zone())

    try:
        pave = trouver_pave(args.device)
        sortie = creer_pointeur()
    except (OSError, SystemExit) as erreur:
        notifier(f"Impossible d'activer le mode tactile : {erreur}")
        sys.exit(1)
    traducteur = Traducteur(
        sortie,
        pave.absinfo(e.ABS_MT_POSITION_X),
        pave.absinfo(e.ABS_MT_POSITION_Y),
        marge=args.marge / 100,
        tap=not args.sans_tap,
        zone=lire_zone(chemin_zone()),
    )

    try:
        # Capturer pendant qu'un doigt est posé laisserait le compositeur
        # croire qu'il l'est toujours.
        while pave.active_keys():
            time.sleep(0.05)
        pave.grab()
        notifier("Mode tactile activé")
        print(f"Pavé : « {pave.name} » ({pave.path}). Ctrl+C pour quitter.")
        for ev in pave.read_loop():
            traducteur.traiter(ev, ev.timestamp())
    except KeyboardInterrupt:
        pass
    finally:
        sortie.close()
        pave.close()  # libère aussi la capture


if __name__ == "__main__":
    main()

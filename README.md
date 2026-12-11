# trackpad-tactile

Le pavé tactile fonctionne comme un écran tactile sans écran : toucher en bas à
gauche du pavé place le curseur en bas à gauche de l'écran.

Nécessite Linux et `python-evdev`.

## Lancer

    sudo python3 trackpad_tactile.py

Ctrl+C rend au pavé son fonctionnement normal.

## Sans sudo

    sudo cp 70-trackpad-tactile.rules /etc/udev/rules.d/
    sudo udevadm control --reload
    sudo udevadm trigger --subsystem-match=input
    python3 trackpad_tactile.py

Avec cette règle, tout programme de ta session peut lire le pavé tactile.

## Raccourci clavier

Installe d'abord la règle udev ci-dessus (un raccourci ne peut pas demander le
mot de passe de `sudo`). Dans CyberRealm : menu pause > General > Custom Binds,
choisis une touche et mets comme commande :

    python3 /home/adrien/Projets/trackpad-tactile/trackpad_tactile.py --basculer

Un appui active le mode tactile, le suivant le désactive.

Pour que le raccourci marche aussi en mode focus, il doit contenir la touche
Super.

## Gestes

| Geste | Effet |
|---|---|
| Poser / glisser un doigt | Place / déplace le curseur |
| Tap à 1, 2, 3 doigts | Clic gauche, droit, milieu |
| Appui physique à 1, 2, 3 doigts | Idem, maintenu (permet le glisser-déposer) |

Le défilement à deux doigts n'est pas géré.

## Options

- `--marge 5` : les 5 % extérieurs du pavé correspondent déjà au bord de l'écran
  (défaut : 3), pour atteindre les coins plus facilement.
- `--sans-tap` : seul l'appui physique clique.
- `--device /dev/input/eventN` : choisir le pavé à la main.

## Tests

    python3 -m unittest

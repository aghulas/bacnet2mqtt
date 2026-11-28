# bacnet2mqtt

Passerelle **BACnet/IP ↔ MQTT** avec **MQTT Discovery Home Assistant** natif, interface web intégrée (**Ingress**) et profils de décodage métier, packagée en **Add-on Home Assistant**.

## Fonctionnalités

- **Découverte BACnet/IP** (`Who-Is` / `I-Am` ou IP statiques) et traversée de VLAN via **BBMD / Foreign Device Registration**.
- **Acquisition hybride** : abonnements **COV** (*Change of Value*) avec repli automatique sur un **polling borné** (`ReadPropertyMultiple` ou `ReadProperty`).
- **Profils de décodage** : exclusion par regex (ex. objets réservés), facteur d'échelle (`scale`), offset, filtrage de valeurs sentinelles (`ignore_values`), libellés `stateText`.
- **Écriture sécurisée (`WriteGuard`)** : lecture seule par défaut, bornes min/max, valeurs autorisées, gestion du **Priority Array** (priorité `16` par défaut, blocage `1..8`, **`Relinquish`**) et écriture directe sur les automates sans `Priority_Array`.
- **Home Assistant MQTT Discovery** : `sensor`, `binary_sensor`, `switch`, `number`, `select` et `climate` apparié.
- **Interface Web (HA Ingress)** : statut des automates, filtrage des points, activation/masquage vers MQTT, test d'écriture direct.

## Installation (Add-on Home Assistant)

1. Dans Home Assistant : **Paramètres → Modules complémentaires → Boutique → ⋮ → Dépôts**, ajouter l'URL du dépôt.
2. Installer **bacnet2mqtt**, démarrer (détection automatique de Mosquitto via Supervisor) et ouvrir l'interface web dans la barre latérale.
3. Pour des profils et appareils avancés, placer votre configuration dans `/config/bacnet2mqtt/config.yaml` (voir [examples/bacnet2mqtt.example.yml](examples/bacnet2mqtt.example.yml)).

## Convention des topics MQTT

- Disponibilité bridge : `bacnet2mqtt/bridge/state` (`online` / `offline` via LWT)
- État d'un point : `bacnet2mqtt/<device_slug>/<point_slug>` (JSON `{value, raw_value, unit, source, updated_at}`)
- Commande : `bacnet2mqtt/<device_slug>/<point_slug>/set`
  - Scalaire : `22.5`, `ON`, `Boost`, `RELINQUISH`
  - JSON : `{"value": 22.5, "priority": 16}` ou `{"action": "relinquish", "priority": 16}`

## Développement & Tests

```bash
cd bacnet2mqtt
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
ruff check src tests ../dev/simulator/sim.py
pytest -v
```

Banc de test Docker Compose (Mosquitto + double simulateur `rich` / `raw`) :

```bash
docker compose -f dev/docker-compose.yml up --build
```

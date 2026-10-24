# Connectors

Connectors are the platforms autoreel **publishes** to. Each one is a folder at
`connectors/<name>/` holding:
- `connector.py`, which defines exactly one concrete subclass of
  [`Connector`](base.py): `validate_credentials()`, `get_limits()` and `publish(reel)`;
- a `README.md` with its setup guide.

Turn connectors on with `ENABLED_CONNECTORS` (comma-separated) or `connectors:` in
`config/settings.yaml`.

| Platform | Folder | Status |
| --- | --- | --- |
| Instagram Reels | [instagram](instagram/) | Phase 5 |

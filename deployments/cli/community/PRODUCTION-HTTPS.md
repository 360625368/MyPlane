# Production HTTPS

The production deployment keeps the HTTP ports used for local health checks and can also serve a public hostname over HTTPS. On the production host, set `PLANE_PUBLIC_HTTPS_URL=https://plane.cashstory.cloud` in the root `.env`. Use an HTTPS origin with no trailing slash, path, or port.

Keep the host's `Caddyfile.https` in the checkout root. It defines the hostname and its Plane and optional local integration routes. Keep existing host-specific routes and verification files in place. The overlay mounts the configuration read-only and reuses the external `plane_plane_tls_data` and `plane_plane_tls_config` volumes. Set `PLANE_TLS_DATA_VOLUME` and `PLANE_TLS_CONFIG_VOLUME` in `.env` only if the host already uses different volume names.

`deploy-production.sh` generates the base production override, then explicitly loads [the versioned HTTPS overlay](docker-compose.https.yml) when the public URL is set. The deployment uses that public origin for the application URLs and trusted origins. It verifies the homepage and `/api/instances/` through Caddy on port 443, with DNS overridden to the host's loopback and TLS verification enabled, before reporting success.

For direct Compose maintenance on a host that has checked out this version, set this in its root `.env`:

```dotenv
COMPOSE_FILE=docker-compose.yml:docker-compose.override.yml:deployments/cli/community/docker-compose.https.yml
```

Preserve `Caddyfile.https` and both external volumes across releases. Check public DNS and HTTPS from outside the host after changes to its ingress or firewall.

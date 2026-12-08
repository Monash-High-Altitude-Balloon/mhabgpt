# ADR-0005: Single Ubuntu VM container deployment

Status: accepted

Date: 2026-10-21

## Context

MHAB-GPT needs a portable server deployment that can be developed on a
workstation, tested before release, updated iteratively, and recovered without
reconstructing machine-local Python environments. Available infrastructure
includes Proxmox, ESXi, Nginx Proxy Manager, and a public hostname.

## Decision

Run Open WebUI and the Drive retrieval sidecar with Docker Compose on one
Ubuntu Server LTS VM. Build versioned images in GitHub Actions, store them in
private GHCR, test each release on a separate staging VM, and promote the exact
same image tags to production. NPM terminates public TLS. SQLite remains on the
VM's block storage with one Open WebUI worker.

The sidecar is reachable only by service DNS on an unpublished Compose network.
It is not placed on a Docker `internal` network because it requires outbound
Google API access.

## Consequences

- Normal deployments are small, reproducible `pull` and `up` operations.
- The same stack works on either Proxmox or ESXi.
- Backups must include application state and credentials, not just image tags.
- Horizontal scaling is intentionally unsupported; it would require PostgreSQL,
  Redis, and shared object storage.
- Upstream Open WebUI upgrades remain deliberate because branding,
  configuration imports, and database migrations require staging validation.

## Amendment (2026-12-07): MHAB NUC in the outbound-only DMZ

The deployment host is now the MHAB NUC in the home rack's DMZ, where the
firewall allows only outbound connections to public addresses. The shape of
ADR-0005 survives (Compose, private GHCR images, unpublished sidecar network,
named volumes), with three changes:

- **Nothing is published at all.** Slack Socket Mode replaces NPM plus the
  WebUI port; there is no local TLS termination.
- **Merge deploys replace manual tag promotion** during the test phase:
  GitHub publishes `:main` and immutable `:main-<shortsha>` per merge, and a
  systemd timer on the NUC polls GitHub and pulls (see ADR-0006). Tagged
  releases remain the promoted, human-pinned artifact.
- **Restore story**: the NUC has no host snapshots; the named-volume backups
  from `scripts/backup.sh` (sidecar state and cache) are the recovery path,
  and the bot is stateless.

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

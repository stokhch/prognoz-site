# The new prognoz system in Proxmox (LXC)

One unprivileged LXC container, Ubuntu 24.04:

| What | Where in the container |
| --- | --- |
| site `prognoz-site`, served by nginx on port 80 | `/srv/prognoz-site/www` (built copy), git checkout in `/srv/prognoz-site/repo` |
| update from GitHub every 15 min (RSS + cache busting, as the Pages workflow) | `prognoz-site-update.timer`, `/usr/local/bin/prognoz-site-update` |
| forecast code `ratan-forecast` (with `GH_TOKEN` or an archive `FC_SRC`) | `/opt/ratan-forecast`, venv `.venv`, command `ratan-forecast` |
| PostgreSQL 16, database and role `prognoz`, schema `sql/001_forecast.sql` | password in `/etc/prognoz/db.env` (root only) |

The historical version (VM 100 `prognoz-fc5`) is not touched.

## Steps (on the Proxmox host, as root)

1. Get the scripts:
   ```
   cd /root && for f in create_ct.sh setup_ct.sh; do curl -fsSLO https://raw.githubusercontent.com/stokhch/prognoz-site/main/deploy/proxmox/$f; done
   ```
2. Check parameters (nothing is created): free CTID, storages, template.
   ```
   CTID=110 STORAGE=local-lvm bash create_ct.sh check
   ```
3. Create and set up. Site only:
   ```
   CTID=110 STORAGE=local-lvm bash create_ct.sh run
   ```
   With the forecast code and PostgreSQL — a GitHub token with read access to `stokhch/ratan-forecast`
   (fine-grained, Contents: read-only); the token is used for the clone only and is not stored:
   ```
   read -s GH_TOKEN; export GH_TOKEN; CTID=110 STORAGE=local-lvm bash create_ct.sh run
   ```
   Without GitHub access: the developers make an archive of the code (`bash make_bundle.sh` in a checkout of
   ratan-forecast), you copy it to the Proxmox host (e.g. `/root/ratan-forecast-<commit>.tar.gz`) and run
   ```
   FC_SRC=/root/ratan-forecast-<commit>.tar.gz CTID=110 STORAGE=local-lvm bash create_ct.sh run
   ```
   Static address instead of DHCP: `IP=192.168.88.130/24 GW=192.168.88.1`.
4. Open `http://<container address>/`. Enter the container: `pct enter 110`.

## Later

- Repair or update the setup: `pct exec 110 -- bash /root/setup_ct.sh`.
- Publish the site at once: `pct exec 110 -- prognoz-site-update force`.
- Snapshot before changes: `pct snapshot 110 before-xxx`; backup: `vzdump 110 --mode snapshot`.
- Real forecast data: load the `rat_ar_spectr` export of the old system with `scripts/pg_load.sh`, then the site exporter
  (`tools/make_site_data.py`) writes `data/*.json`; scheduling of these steps comes with the export from the old system.

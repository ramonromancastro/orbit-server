# Orbit Enterprise Server

[![License](https://img.shields.io/badge/license-AGPLv3-blue.svg)](LICENSE)

Orbit Enterprise Server is a centralized Linux fleet patch management and orchestration platform. Its FastAPI backend and web dashboard support inventory inspection, security auditing, task scheduling and application user management.

## Versioning

The server version is stored in `VERSION` and the manager version in `orbitctl`.
Each change updates the affected version following Semantic Versioning.
Increment the major version for incompatible changes, minor for compatible
features, and patch for compatible fixes. During a prerelease, increment the
prerelease number for successive builds. The manager and server are versioned
independently.

## Contents

- [Requirements](#requirements)
- [Installation](#installation)
- [Managing Orbit](#managing-orbit)
- [Configuration](#configuration)
- [Fleet dashboard and task execution](#fleet-dashboard-and-task-execution)
- [Application users](#application-users)
- [Files and directories](#files-and-directories)
- [Initial credentials](#initial-credentials)
- [Reverse proxy](#-reverse-proxy-nginx--apache)
- [License](#-license)

## Requirements

- Linux with systemd, Python 3.11 or newer and the Python venv module for Orbit Server. The installed virtual environment must use this interpreter.
- `orbitctl` itself requires Python 3.8 or newer. Use `--python-bin /usr/bin/python3.11` (or another suitable interpreter) during installation or update when the system default is older. The manager checks the selected interpreter before deployment.
- Network access to GitHub and Python package indexes for downloads and dependency installation.
- Root privileges for installation, updates and system administration.
- System tools including `systemctl`, `useradd` and `groupadd`. Firewalld is optional.
- A TLS-terminating reverse proxy is recommended for public access.

## Fleet dashboard and task execution

The dashboard summarizes managed hosts, available updates, queued jobs, failed executions, compliance and pending reboots. Charts show the top hosts by pending package count and severity, unique security packages, operating systems, agent versions, tags and global execution statuses. Empty charts display a status message while data is unavailable or there is nothing to show. Open **Execution Audit Log** from the sidebar to inspect individual results and their terminal output.

Tasks are retained until their results are acknowledged. The agent records execution locally and retries delivery after communication failures. Inspect the audit log and the host before rescheduling a task whose outcome is unknown.

When scheduling an update, enable the optional reboot after success to create a dependent reboot task. The server releases it only after receiving a verified update result. With Orbit Agent 1.0.1 or later, the agent checks for the dependent reboot after finishing the current batch in the same run. It rechecks package consistency and target versions, then schedules the OS reboot for one minute later. A failed or unverified update does not authorize a reboot. If communication fails, the agent stops and the queued task can be checked on a later run. Canceling the update in the queue also cancels its dependent reboot.

Update both server and agents to compatible versions before relying on conditional reboots. Supervision alerts do not terminate package updates. An agent may block further tasks when update recovery requires manual review. See the agent README for recovery procedures and timer settings.

## Installation

The extensionless `orbitctl` executable is a Python 3 program. From a checkout:

```bash
chmod +x orbitctl
./orbitctl versions
sudo ./orbitctl install --download latest --path /opt/orbit-server --port 8000
./orbitctl status
```

To install directly from GitHub after publication:

```bash
curl -fsSL https://raw.githubusercontent.com/ramonromancastro/orbit-server/main/orbitctl | sudo python3 - install --download latest
```

Preview an installation before making changes:

```bash
sudo ./orbitctl install --dry-run --download v1.2.3
```

The installer checks for conflicting paths, service files, configuration, accounts, data directories and ports. It creates a dedicated `orbit` system account, a virtual environment, a systemd unit and log rotation configuration. If firewalld is active, it opens the configured TCP port when needed and records rules it creates.

`--download auto` uses the local checkout when available and otherwise downloads the latest GitHub tag. `latest` selects the first tag returned by GitHub. Specify a tag to pin a version. The installation path must be absolute, outside protected directories and under root-controlled parent directories.

The manager upgrades pip in the new virtual environment before installing `requirements.txt`. The requirements include minimum versions for pip and setuptools so installation tools are covered by dependency audits. To audit the installed environment without changing it, install `pip-audit` in a separate virtual environment and use `pip-audit --path` with the server environment's `site-packages` directory.

Gunicorn uses `orbit_worker.OrbitWorker` from `orbit_worker.py`. It passes `ORBIT_ROOT_PATH` to Uvicorn, so the public prefix is preserved behind a reverse proxy. An empty value serves Orbit at `/`. On update, `orbitctl` migrates the standard legacy Uvicorn worker in the systemd unit while preserving other settings. If the unit uses a custom worker, the update stops before changing the service; review and migrate its `ExecStart` to `orbit_worker.OrbitWorker` first.

Use `./orbitctl --help` or `./orbitctl install --help` for available options. `--version` and `-v` show the manager version.

Installation and update options include `--path` for the application directory,
`--download` for the source tag, and `--python-bin` for the interpreter used
to create the virtual environment. Updates default to the latest tag and the
recorded path and interpreter. Changing `--path` during an update moves the
deployment to the new path and updates the service paths.

## Managing Orbit

The manager uses colored status messages by default. Green indicates success,
yellow warnings, red errors and cyan information. Use `--no-color` to disable
ANSI colors, including in redirected output. The option can appear before or
after the command.

```bash
./orbitctl --no-color status
./orbitctl users list --no-color
```

Version and user listings are displayed as tables. Log output is passed through
unchanged.

Commands return exit code `0` on success and a nonzero code on failure.
An inactive or missing service makes `status` fail. Invalid command-line
arguments return `2`, and an interrupted command returns `130`.
`check-update` returns `0` when the check succeeds, including when an
update is available.

### Service and logs

```bash
./orbitctl status
sudo ./orbitctl start
sudo ./orbitctl stop
sudo ./orbitctl restart
sudo ./orbitctl logs --lines 50
sudo ./orbitctl logs --stream error --follow
sudo ./orbitctl logs --journal --follow
```

`status` reports the installed version and paths, systemd enablement, current
activity and the main PID. A dash indicates that systemd has no main PID.

`logs` reads the service output and error files by default. Choose `--stream all`, `output` or `error` for file logs. `--journal` reads systemd journal entries instead. Log access depends on filesystem and journal permissions.

### Existing installations

An installation created by the old installer can be registered with `adopt`:

```bash
sudo ./orbitctl adopt --dry-run
sudo ./orbitctl adopt
```

Adoption checks the systemd unit, source path, virtual environment, environment file and ownership of data and log directories. It records the installation without changing its configuration, data, accounts or firewall rules. Use `--path` and `--config` to verify inferred values, and `--yes` for noninteractive confirmation. Custom service layouts may require manual review.

### Updates

```bash
./orbitctl check-update
./orbitctl check-update --include-prerelease
sudo ./orbitctl update --dry-run --download latest
sudo ./orbitctl update --download v1.2.3
sudo ./orbitctl update --download latest --port 8081
sudo ./orbitctl update --download latest --no-backup
```

`check-update` compares the installed server version with semantic version tags
on GitHub. Stable installations exclude prereleases unless
`--include-prerelease` is supplied. Prerelease installations include them by
default. The command displays the newest matching tag and an update command
when available. It makes no system changes and requires network access.

Updates use the recorded installation path and configuration. Omitted settings are preserved. The manager backs up the previous code and virtual environment and attempts to restore them if deployment fails. Successful updates retain the backup directory until uninstall. The service is restarted if it was running.

`--backup` retains the previous code and virtual environment and is the default.
`--no-backup` removes the temporary previous deployment after a successful
update. Rollback remains available during the update. Earlier retained backups
are left untouched. Neither option backs up persistent data.

### Uninstall

```bash
sudo ./orbitctl uninstall --dry-run
sudo ./orbitctl uninstall
# Remove retained configuration, data and logs as well
sudo ./orbitctl uninstall --purge
```

Normal uninstall removes managed code, backups and service resources while retaining data and configuration. Purge requires confirmation and can be run after normal uninstall. Use `--yes` for noninteractive purge. Only firewall rules recorded as created by the manager are removed.

Update backups contain code and the virtual environment. Back up
`/var/lib/orbit-server` and the environment file separately before maintenance
if you need a recoverable copy of application data and secrets.

## Configuration

Inspect or change settings through `config`:

```bash
sudo ./orbitctl config show
sudo ./orbitctl config get --port
sudo ./orbitctl config set --port 8081 --workers 4 --dry-run
sudo ./orbitctl config set --port 8081 --workers 4
sudo ./orbitctl config set --root-path /orbit
sudo ./orbitctl config set --workers auto --no-restart
```

Changes preserve settings that were not supplied. The manager checks port conflicts, adjusts its managed firewall rules and updates installation metadata. When the service is running, it restarts it and attempts to restore the previous configuration if restart fails. With `--no-restart`, changes take effect at the next start or restart.

API tokens and JWT secrets are masked in output. Use `config get --api-token --reveal` or `config show --reveal` only when needed. Passing secrets as command arguments can expose them in shell history and process listings. Setting `--api-token auto` or `--jwt-secret auto` generates a new secret. Rotating the JWT secret invalidates existing sessions.

### Settings

These options are accepted by `install`, `update` and `config set`. The table shows fresh-install defaults.

| CLI option | Environment variable | Default |
| --- | --- | --- |
| `--host` | `ORBIT_HOST` | `0.0.0.0` |
| `--port` | `ORBIT_PORT` | `8000` |
| `--root-path` | `ORBIT_ROOT_PATH` | Empty |
| `--workers` | `ORBIT_WORKERS` | `auto` (available CPUs + 1) |
| `--api-token` | `ORBIT_API_TOKEN` | `auto` (random) |
| `--jwt-secret` | `ORBIT_JWT_SECRET` | `auto` (random) |
| `--max-global-results` | `ORBIT_MAX_GLOBAL_RESULTS` | `30` |
| `--max-security-events` | `ORBIT_MAX_SECURITY_EVENTS` | `200` |
| `--results-retention-days` | `ORBIT_RESULTS_RETENTION_DAYS` | `30` |
| `--offline-threshold-days` | `ORBIT_OFFLINE_THRESHOLD_DAYS` | `30` |

A retention value of `0` disables result pruning. The root path is a public URL prefix for a reverse proxy. The backend still accepts requests without the prefix.

## Application users

The `users` commands manage Orbit web accounts through the local administration API. The service must be running. An administrator password is requested interactively, and new passwords are entered without echo.

```bash
sudo ./orbitctl users list
sudo ./orbitctl users create alice --role operator
sudo ./orbitctl users update alice --role user
sudo ./orbitctl users update alice --rename alice2
sudo ./orbitctl users password alice2
sudo ./orbitctl users delete alice2
sudo ./orbitctl users --admin anotheradmin list
```

Roles are `administrator`, `operator` and `user`. New usernames must have at least 5 characters and new passwords at least 15 characters. Deletion prompts for confirmation unless `--yes` is supplied. The authenticated administrator cannot delete their own account, and the server protects the last administrator. Password changes revoke existing sessions for that account. Role changes take effect on subsequent requests.

## Files and directories

| Path | Purpose |
| --- | --- |
| `/opt/orbit-server` | Default application and virtual environment |
| `/var/lib/orbit-server` | Persistent data, including application users |
| `/var/log/orbit` | Service output and error logs |
| `/etc/default/orbit-server` or `/etc/sysconfig/orbit-server` | Runtime environment and secrets |
| `/etc/systemd/system/orbit-server.service` | systemd service |
| `/etc/logrotate.d/orbit-server` | Log rotation policy |
| `/etc/orbit-server/installation.json` | Root-managed installation record |

The environment file is written with mode `0600`. Keep it and backups containing secrets protected.

## Initial credentials

A new server seeds the `admin` account with password `orbitadmin`. Change it immediately after installation:

```bash
sudo ./orbitctl users password admin
```

The command first authenticates with an administrator, then prompts for the new password.

## 🛡️ Reverse Proxy (Nginx / Apache)

For production deployments, placing Orbit Server behind a TLS-terminating reverse proxy is strongly recommended.

### Option 1: Root Domain Deployment (`/`)

For setups where Orbit runs at the apex or dedicated subdomain level (e.g., `https://orbit.company.local`).

#### Nginx Configuration

```nginx
server {
    listen 443 ssl http2;
    server_name orbit.company.local;

    ssl_certificate /etc/ssl/certs/orbit.crt;
    ssl_certificate_key /etc/ssl/certs/orbit.key;

    location / {
        proxy_pass http://127.0.0.1:8000/;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

#### Apache Configuration

```apache
<VirtualHost *:443>
    ServerName orbit.company.local

    SSLEngine on
    SSLCertificateFile /etc/ssl/certs/orbit.crt
    SSLCertificateKeyFile /etc/ssl/certs/orbit.key

    ProxyPreserveHost On
    ProxyPass / http://127.0.0.1:8000/
    ProxyPassReverse / http://127.0.0.1:8000/

    RequestHeader set X-Forwarded-Proto "https"
</VirtualHost>
```

### Option 2: Subdirectory / Context Deployment (e.g., `/orbit-server`)

If Orbit Server must share an existing domain under a dedicated path prefix (e.g., `https://services.company.local/orbit-server`):

#### 1. Set the `ORBIT_ROOT_PATH` Variable

Set the public prefix through the manager:

```bash
sudo ./orbitctl config set --root-path /orbit-server
```

This updates the environment file and restarts the service if it is running.
The backend continues to accept requests at `/` as well as through the proxy.

#### 2. Configure Reverse Proxy Upstream Rules

##### Nginx

Forward requests to the backend with the prefix removed. The trailing slash in
`proxy_pass` below performs this rewrite. Set `ORBIT_ROOT_PATH` to the public
prefix and use the trailing-slash URL in the browser. The backend still listens
on its configured host and port.

```nginx
server {
    listen 443 ssl http2;
    server_name services.company.local;

    ssl_certificate /etc/ssl/certs/services.crt;
    ssl_certificate_key /etc/ssl/certs/services.key;

    # Redirect naked directory requests to canonical trailing slash
    location = /orbit-server {
        return 301 /orbit-server/;
    }

    location /orbit-server/ {
        proxy_pass http://127.0.0.1:8000/;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-Prefix /orbit-server;
    }
}
```

##### Apache

Ensure `mod_proxy`, `mod_proxy_http`, and `mod_headers` are enabled. Define the `X-Forwarded-Prefix` header:

```apache
<VirtualHost *:443>
    ServerName services.company.local

    SSLEngine on
    SSLCertificateFile /etc/ssl/certs/services.crt
    SSLCertificateKeyFile /etc/ssl/certs/services.key

    # Forward context path and scheme indicators
    RequestHeader set X-Forwarded-Proto "https"
    RequestHeader set X-Forwarded-Prefix "/orbit-server"

    ProxyPreserveHost On
    ProxyPass /orbit-server/ http://127.0.0.1:8000/
    ProxyPassReverse /orbit-server/ http://127.0.0.1:8000/
</VirtualHost>
```

## 📄 License

This software is released under the **GNU Affero General Public License v3 (AGPLv3)**. See [LICENSE](LICENSE).

## 🤖 Acknowledgments & Development Note

This project was developed with the assistance of AI tools.

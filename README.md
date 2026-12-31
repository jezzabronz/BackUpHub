<h1><img src="app/static/logo.svg" alt="BackUpHub" height="90"></h1>

*Always have a backup partner.*

Incremental backups between Linux machines, set up entirely from a web page on each one, with Home Assistant alerts when something goes wrong.

- **Encrypted backups to another machine.** Files are encrypted before they leave. The backup server cannot read them, and a hacked client cannot delete old ones.
- **Plain backups to a local disk.** Dated folders of ordinary files that you can open directly.
- **Schedules**, set per job in the browser.
- **Live progress**: a progress bar and the file being backed up right now.
- **Browse and restore from either machine**, as normal files. If the client dies, the server's page has a full recovery guide.
- **Phone alerts** for failed or overdue backups, lost connections and low storage.

Built on [restic](https://restic.net), its [REST server](https://github.com/restic/rest-server) and rsync.

> **Early software.** Test a restore before you rely on it. Not built yet:
> - Removing old backups automatically. Watch your free space.
> - Database and VM snapshots. Copying a running database or VM may not give a usable backup, so back up a dump or snapshot instead.
> - A built-in VPN. Use it on a trusted LAN or your own VPN, and do not expose it to the internet.

## Contents

1. [What you need](#what-you-need)
2. [Install the server](#1-install-the-server)
3. [Install the client](#2-install-the-client)
4. [Create a backup and test it](#3-create-a-backup-and-test-it)
5. [Home Assistant and phone alerts](#4-home-assistant-and-phone-alerts)
6. [If a machine dies](#if-a-machine-dies)
7. [Updating](#updating) · [Settings](#settings) · [Troubleshooting](#troubleshooting) · [Security](#security) · [Development](#development)

## What you need

- Two Linux machines, 64-bit Intel/AMD or ARM. The **client** has the files. The **server** stores the backups.
- [Docker Engine with the Compose plugin](https://docs.docker.com/engine/install/) on both. Check with `docker compose version`.
- The client must be able to reach the server on TCP ports **8443** (web page and pairing) and **8200** (backup data).

If your user is not in the `docker` group, put `sudo` before each `docker` command.

## 1. Install the server

**Choose the storage folder.** It should be on the backup disk, not the system disk. The folder must exist: if the disk is missing later, the server refuses to start instead of filling the system disk.

```bash
sudo mkdir -p /path/to/backup-disk/backuphub
```

**Download and start it**, using your folder in the `echo` line:

```bash
mkdir -p ~/backuphub && cd ~/backuphub
curl -fsSL -o docker-compose.yml https://raw.githubusercontent.com/jezzabronz/BackUpHub/main/docker-compose.server.yml
echo 'STORAGE_PATH=/path/to/backup-disk/backuphub' > .env
docker compose up -d
docker compose logs
```

**Set it up in the browser:**

1. Open `https://SERVER_ADDRESS:8443`. Your browser warns about the certificate because the server made its own. Continue past it.
2. Enter the **setup code** from the log and choose a password.
3. Under **Storage**, save the address clients will use, such as `192.168.1.20`. It cannot be changed while clients are paired, so give the server a fixed address first.
4. Under **Add a client**, enter a name and choose **Create pairing code**. It works once, for an hour.

## 2. Install the client

```bash
mkdir -p ~/backuphub && cd ~/backuphub
curl -fsSL -o docker-compose.yml https://raw.githubusercontent.com/jezzabronz/BackUpHub/main/docker-compose.yml
docker compose up -d
docker compose logs
```

1. Open `https://CLIENT_ADDRESS:8443`, enter the setup code from the log and choose a password.
2. Paste the pairing code and choose **Pair**.
3. **Save the recovery key somewhere other than this machine**, such as a password manager and a printed copy. If you lose this machine and the key, nobody can open the backups.

The client container runs as root with read-only access to the whole filesystem, so you can choose any folder.

## 3. Create a backup and test it

1. On the client's page, under **Add a job**, name it, add a small folder, choose a schedule and save.
2. Choose **Back up now** and wait for **Last run ok**. "Some files skipped" (a warning) means some files could not be read or changed during the copy.
3. Choose **Browse and restore** and download a file.
4. On the **server's** page, choose **Browse and restore** and enter the recovery key. This proves you could recover without the client.

Then add your bigger folders. The first backup copies everything, and later ones send only changes. A backup missed because the machine was off runs when it is back on.

## 4. Home Assistant and phone alerts

Needs Home Assistant 2024.12 or newer.

### Which machine should I add?

Add the **client**: it reports its jobs, whether it can reach the server, and the server's storage. Add the **server** too if you can. It notices when a client stops checking in, and covers several clients. If Home Assistant runs on the machine being backed up, it cannot alert you when that whole machine is down.

### Install the integration

**With [HACS](https://hacs.xyz)** (recommended):

1. In Home Assistant, open **HACS**, then the three-dot menu, then **Custom repositories**.
2. Add `https://github.com/jezzabronz/BackUpHub` with the type **Integration**.
3. Search HACS for **BackUpHub** and download it.
4. Restart Home Assistant.

**Without HACS:** copy [`custom_components/backuphub`](custom_components/backuphub) into the `custom_components` folder beside your `configuration.yaml`, creating that folder if needed. Then restart Home Assistant.

### Connect it

1. On the BackUpHub page, under **Monitoring and phone alerts**, choose **Create connection code** and copy it. The code can only read status.
2. In Home Assistant, go to **Settings > Devices & services > Add integration** and choose **BackUpHub**.
3. Enter the machine's address, such as `192.168.1.10`, and paste the code.

Repeat for the other machine if you want both.

### Turn on phone alerts

You need the [Home Assistant app](https://companion.home-assistant.io) on your phone, signed in, with notifications allowed.

1. Import the blueprint:

   [![Import the blueprint into Home Assistant](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fjezzabronz%2FBackUpHub%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fbackuphub%2Falerts.yaml)

   Or go to **Settings > Automations & scenes > Blueprints > Import blueprint** and paste:
   `https://github.com/jezzabronz/BackUpHub/blob/main/blueprints/automation/backuphub/alerts.yaml`
2. Create an automation from **BackUpHub phone alerts**. Choose the **Backup problem** sensor, your phone and a daily reminder time.
3. Make another automation for each extra phone or machine.

**Test it:** create a job that backs up a folder, rename that folder, and run the job. Your phone should get an alert within about a minute. Rename it back and run the job again, and you are told it is fixed.

### What you are alerted about

| Problem | When |
|---|---|
| Backup failed | The last finished run failed |
| Backup overdue | No good backup 2 hours after one was due |
| Server unreachable | The client has not reached it for 10 minutes |
| Client missing | The server has not heard from it for 10 minutes (add the server to get this) |
| Storage low | 85% full. Change it on the BackUpHub page |
| Storage service stopped | It is restarted automatically. You hear about it if it stays down |
| BackUpHub unreachable | Home Assistant could not read it 5 times in a row, about 5 minutes |

### Entities

| Entity | Meaning |
|---|---|
| Backup problem | On if anything above is wrong. Its `summary` attribute says what |
| Backup server / *client* connection | Whether the other machine is connected |
| Backup storage used / free | The server's backup disk |
| Plain backup disk used / free | The local disk, if you have plain jobs |
| *Job* status | Never run, running, OK, some files skipped, or failed |
| *Job* last good backup | When it last worked |

New jobs appear by themselves.

The BackUpHub icon needs Home Assistant 2026.3 or newer, and appears once the integration is installed and Home Assistant has restarted. Everything else works on older versions.

### Other monitoring tools

`GET https://ADDRESS:8443/api/monitor` returns the same status as JSON, with the header `Authorization: Bearer TOKEN`. The token is the `t` value inside the connection code, which is URL-safe base64 of a small JSON object.

## If a machine dies

Open the server's page and choose **Open the recovery guide**. In short:

- **A few files:** choose **Browse and restore**, enter the recovery key and download them.
- **Everything, to a disk or share:** mount it on the server under `/mnt`, then use **Restore everything**.
- **A new machine:** install the client on it, choose **Replace this machine** on the server, and pair it using that code and the recovery key.
- **The server's system disk died:** install the server again with the same `STORAGE_PATH`. Existing backups are found automatically.
- **Without BackUpHub:** the backups are ordinary restic repositories, and the recovery key is the password.

```bash
sudo restic -r /path/to/backup-disk/backuphub/CLIENT_ID snapshots
sudo restic -r /path/to/backup-disk/backuphub/CLIENT_ID restore latest:/host --target /mnt/recovery
```

`latest` is the newest backup of any job. With several jobs, use an ID from the `snapshots` list instead.

## Updating

```bash
cd ~/backuphub
docker compose pull
docker compose up -d
```

HACS shows integration updates separately. Settings and backups are kept.

## Settings

Everything is set in the web pages except these, which go in `~/backuphub/.env`:

| Name | Machine | Meaning |
|---|---|---|
| `STORAGE_PATH` | Server | Folder for encrypted backups. Required |
| `PLAIN_PATH` | Client | Folder for plain backups. The default is `./plain`. Use a different disk from the originals, or both are lost together. It is never copied into a plain backup, and a backup that would not fit is refused |

Restores can go to `~/backuphub/restore`, or to anything under `/mnt` or `/media`. To offer another place, add a line under `volumes` such as `- /path/to/disk:/targets/mydisk`.

`~/backuphub/data` holds the settings, logins and keys. Keep it private.

## Troubleshooting

| Problem | Try |
|---|---|
| Server will not start: `bind source path does not exist` | The backup disk is not mounted, or `STORAGE_PATH` is wrong |
| Lost the setup code | `docker compose logs` |
| Forgot the web password | `docker compose down`, `sudo rm data/auth.db`, `docker compose up -d`, then use the new setup code from the log. Backups are not affected |
| Pairing cannot reach the server | Check the saved address, and that a firewall allows ports 8443 and 8200 |
| Port 8443 is already in use on the client | Change the first number in `ports`, such as `"8444:8443"`. For Home Assistant, set both numbers and add `HUB_PORT: "8444"` under `environment` |
| Port 8443 is already in use on the server | Set both numbers to the new port and add `HUB_PORT` with it under `environment`, before pairing |
| Schedule runs at the wrong hour | It uses the machine's own clock and time zone. The time is shown beside the schedule |
| Home Assistant says the code belongs to a different machine | Check the address. If `data` was deleted, make a new code |

## Security

- Traffic is encrypted with TLS. Pairing and monitoring codes include the machine's certificate fingerprint, so an impostor is rejected.
- Files are encrypted on the client. The server only sees the key if you enter it there to browse, and then keeps it in memory for up to 30 minutes after its last use.
- The client cannot delete or overwrite backups on the server. Someone with root on the server can still delete them, but not read them.
- The client stores its recovery key, so anyone with root on the client, or its web password, can read its backups.

## Development

```bash
git clone https://github.com/jezzabronz/BackUpHub.git && cd BackUpHub
docker build -t backuphub:dev .
tests/run.sh        # app tests, in parallel
tests/ui.sh /tmp    # both web pages in a real browser; saves screenshots
tests/ha.sh         # integration and alerts in a throwaway Home Assistant
```

## Licence

[GPL-3.0](LICENSE). Not affiliated with any other hub.

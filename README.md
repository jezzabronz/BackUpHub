# Backup Hub

Incremental backups between Linux machines, set up from a web page on each one. A client backs up its files to a server, encrypted, and can also keep plain dated copies on its own disks. Built on [restic](https://restic.net) and rsync.

**Status: early.** Keep it on a trusted LAN or VPN. Not built yet: automatic removal of old backups, alerts, database and VM snapshots, and a built-in VPN. Copying the files of a running database or VM may not give a usable backup, so back up a dump or snapshot instead.

You need Docker with Compose on both machines.

## 1. Install the server (stores the backups)

    git clone https://github.com/jezzabronz/backup-hub.git ~/backup-hub
    cd ~/backup-hub
    sudo mkdir -p /path/to/backup-disk/backup-hub
    echo 'STORAGE_PATH=/path/to/backup-disk/backup-hub' > .env
    docker compose -f docker-compose.server.yml up -d --build
    docker logs backup-hub

Open `https://SERVER_ADDRESS:8443`. The browser warns about the certificate because the server made its own. Enter the setup code from the log, choose a password, set the server's address, then create a pairing code.

## 2. Install the client (the machine being backed up)

    git clone https://github.com/jezzabronz/backup-hub.git ~/backup-hub
    cd ~/backup-hub
    docker compose up -d --build
    docker logs backup-hub

Open `https://CLIENT_ADDRESS:8443`, finish setup and paste the pairing code. **Save the recovery key somewhere other than this machine.** Encrypted backups cannot be opened without it. Then add a job, choose its folders and set a schedule.

The client container runs as root and can read the whole filesystem, so that any folder can be chosen. Anyone who can sign in to its web page can read those files.

Plain backups go in `./plain`. To use another disk, put `PLAIN_PATH=/path/to/folder` in `.env`.

## If a machine dies

Open the server's web page and choose **Open the recovery guide**. It covers downloading files, restoring to a disk or share, moving to a new machine, and recovering without this app.

## Update

    git pull
    docker compose up -d --build        # client
    docker compose -f docker-compose.server.yml up -d --build        # server

## Tests

    docker build -t backup-hub:dev .
    tests/run.sh
    tests/ui.sh /tmp        # real browser; saves screenshots to the folder given

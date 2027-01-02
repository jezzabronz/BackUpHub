<h1><img src="app/static/logo.svg" alt="BackUpHub" height="90"></h1>

*Always have a backup partner.*

Incremental backups between Linux machines, set up entirely from a web page on each one, with Home Assistant alerts when something goes wrong.

- **One install for every machine.** Choose in the browser whether it is a client, a server or both.
- **Compact backups, for your own server.** Compressed, with identical data stored once, so a big file that changes a little takes little extra space. Browse them on the server's page without a key.
- **Encrypted backups, for someone else's server.** Files are encrypted before they leave, and the backup server cannot read them.
- **Or in the cloud**: encrypted backups sent straight to Backblaze B2, Amazon S3 or any storage compatible with S3.
- **Or readable backups**: dated folders of ordinary files on the server's disk that you can open without BackUpHub. You choose per job, and a hacked client cannot delete old backups of any kind.
- **Clean up**: delete files you now leave out from the old backups too, after seeing what would go.
- **Schedules**, set per job in the browser.
- **Live progress**: a progress bar and the file being backed up right now.
- **Browse and restore from either machine**, as normal files and folders in the **Explorer** tab. Photos, videos, PDFs and text open in the page, with arrows to the next one. Text that has an older version can be compared with it, line by line. If the client dies, the server's page has a full recovery guide.
- **Apps for Windows and Intel Macs**, with a normal installer, a tray icon and their own window. No Docker needed. Newer Macs are coming later.
- **Whole-machine restore** of a Linux machine onto an empty disk, from a USB stick.
- **Remote clients**: back up from another network through Tailscale, built in, with no router ports to open.
- **Servers can back up to other servers**, and one machine can be a server and a client at once.
- **Quotas and graphs**: give each client its own share of the disk, and see what each backup uses, how it grows, and how recent backups went.
- **Trash can** for each job: deleted files stay restorable for 6 months, or as long as you choose.
- **Old backups thinned out** to daily, weekly and monthly ones, by the server only.
- **Proof that it works**: every week it reads some files back and compares them with the originals, and the server reads its whole disk again every 30 days to find damaged data.
- **Databases copied safely**: SQLite, and PostgreSQL, MySQL and MariaDB in Docker.
- **A warning when far more files change than usual**, which can be ransomware. Old backups are then kept until you have looked.
- **Keep forever**: mark a backup that must never be thinned out.
- **Phone alerts** for failed or overdue backups, lost connections and low storage, through Home Assistant, ntfy or email, and a summary every week if you like.
- **Search every backup by name**, including files that were deleted long ago.
- **Speed limits** by time of day, and **two-step sign-in** with an authenticator app.
- **A photo timeline** of every photo in the backups by month, including deleted ones.
- **Suggestions for what to leave out**: caches and other things that programs make again by themselves.
- **A forecast** of when the backup disk will be full.

Built on [restic](https://restic.net), its [REST server](https://github.com/restic/rest-server) and rsync.

> **Early software.** Test a restore before you rely on it. Copying a running virtual machine may not give a usable backup, so back up a snapshot of it instead. Databases other than [these](#databases) need a dump of their own too.
>
> Do not open its ports to the internet. To reach a server on another network, use [Tailscale](#remote-clients).

## Contents

1. [What you need](#what-you-need)
2. [Install it](#1-install-it)
3. [Create a backup and test it](#2-create-a-backup-and-test-it)
4. [Home Assistant and phone alerts](#3-home-assistant-and-phone-alerts)
5. [Backups for a friend](#backups-for-a-friend)
6. [If a machine dies](#if-a-machine-dies)
7. [Updating](#updating) · [Settings](#settings) · [Troubleshooting](#troubleshooting) · [Security](#security) · [Development](#development)

## What you need

- Two Linux machines, 64-bit Intel/AMD or ARM. The **client** has the files. The **server** stores the backups.
- [Docker Engine with the Compose plugin](https://docs.docker.com/engine/install/) on both. Check with `docker compose version`.
- The client must be able to reach the server on TCP ports **8443** (web page and pairing) and **8200** (backup data).

If your user is not in the `docker` group, put `sudo` before each `docker` command.

## 1. Install it

It is the same on every machine. Start with the server, because the client needs a code from it.

```bash
mkdir -p ~/backuphub && cd ~/backuphub
curl -fsSL -o docker-compose.yml https://raw.githubusercontent.com/jezzabronz/BackUpHub/main/docker-compose.yml
docker compose up -d
docker compose logs
```

Open `https://MACHINE_ADDRESS:8443`. Your browser warns about the certificate because the machine made its own. Continue past it, enter the **setup code** from the log and choose a password. Then choose what the machine should do:

- **Store backups for other machines** (a server). Choose the disk, and check the address that other machines will use. It cannot be changed while clients are connected, so give the server a fixed address first. Then make a pairing code for the first client. It works once, for an hour.
- **Back up this machine** (a client). Paste the pairing code, and **save the recovery key somewhere other than this machine**, such as a password manager and a printed copy. If you lose this machine and the key, nobody can open its encrypted backups.
- **Both**. See [Server and client on one machine](#server-and-client-on-one-machine).

You can leave the steps at any time with **Finish later**, and add the other role later under **Settings**.

**The backup disk.** Disks mounted under `/mnt` or `/media` are listed. For a disk mounted anywhere else, put its folder in `~/backuphub/.env` and run `docker compose up -d` again:

```bash
echo 'STORAGE_PATH=/path/to/backup-disk/backuphub' >> .env
```

BackUpHub puts a small marker file in the folder. If the disk is missing later, it stops and alerts you instead of filling the system disk.

The container runs as root with read-only access to the whole filesystem, so that a client can back up any folder. On a machine that will only ever be a server, you can remove the `/:/host` line from `docker-compose.yml`.

## 2. Create a backup and test it

1. On the client's page, open **Jobs** and choose **Add a job**. Name it, open a small folder and choose **Add this folder**, choose a schedule and save.
2. Choose **Back up now** and wait for **Last run ok**. "Some files skipped" (a warning) means some files could not be read or changed during the copy.
3. Choose **Browse and restore**, click a file and download it. **List** and **Icons** change how files are shown.
4. On the **server's** page, open **Clients** and choose **Browse** beside the job. If it is encrypted, choose **Browse** beside **Encrypted backups** and enter the recovery key. This proves you could recover without the client.

### Get a deleted file back

Choose **Browse and restore**, then **Trash can** at the bottom of the folder tree. It has every file that was in an earlier backup and has since been deleted, in its old folder. A file that was created and deleted between two backups was never saved.

For readable backups it is also a normal folder, `Trash`, beside the dated folders on the server's disk. Its files take no extra space while a dated backup still has them.

### Find an older version of a file

Choose **Browse and restore**, then **Recently changed files**. It shows the folders and files that were replaced or deleted in the last 24 hours, 7 days or 30 days. Click a file to download or restore any version that was backed up, even if the file is gone now. When you browse by date, click a file and choose **Older versions**.

You get one version per backup, so a file saved twice between two backups keeps only the second. If a file took the place of a folder with the same name, look for the old folder with **Browse by date**.

### Search every backup

Open the **Explorer** tab, type parts of the name or folder under **Find a file in every backup**, and choose **Search**. It looks in the newest backup of each job, and in everything that was deleted since the oldest one. Click a file to see its versions. The first search reads the lists of all files, which can take a few minutes with many of them.

The server cannot search encrypted backups. Search on the client's page for those, or unlock them on the server and use **Browse**.

### Look through your photos

Open the **Photos** tab. It shows every photo and film in the backups, month by month, whichever job or backup they are in. Deleted ones are marked, and **Restore** gets them back.

- The date comes from the name if there is one in it, as phones do, and otherwise from the file.
- iPhone photos (HEIC) and most raw camera files are shown too. Films have no small picture.
- Small pictures are only kept in memory, so the first look at a month can be slow with compact and encrypted backups.
- The server cannot show photos in encrypted backups. Look on the client's page for those.

### Old backups

On the server's page, open **Clients** and choose **Old backups** on a client's card. By default the server keeps:

- every backup from the last 2 days
- then the last one of each day for 14 days, each week for 8 weeks and each month for 6 months
- deleted files for 6 months, in the trash can

Anything older than 6 months is deleted for good. Choose **Show what would be deleted** to check your numbers before saving.

- This is on for new clients. Clients from before version 0.7 keep everything until you turn it on.
- Ages count back from the newest backup of each job. A machine that has been off for a year still has its history, and the newest backup is never deleted.
- A client cannot change these settings or delete anything.
- The server cannot open encrypted backups, so it cannot thin them by itself. The client can, using the server's settings: under **Jobs** on its page, in **Old encrypted backups**, choose **Show what would be deleted**, or turn on **Delete old encrypted backups automatically**. The recovery key stays on the client.
- After a client deletes encrypted backups, the server keeps a safety copy for 14 days that the client cannot reach, and **Put back deleted backups** returns them. So a hacked client still cannot destroy backups. The disk space is freed after those 14 days, and the client can delete again then.

### Keep a backup forever

Choose **Browse and restore**, pick the backup under **Backup from**, then **Keep forever**. You can add a note, such as "before the move". It is then never thinned out. **Clean up** still removes the files you tell it to, from this backup too.

It can be undone on the server's page. A client can only undo it for encrypted backups, so a hacked client cannot let go of the others.

### When far more files change than usual

If at least 500 files were changed or deleted since the backup before, and that is far more than usual for the job, you get a warning on the page and through your [phone alerts](#3-home-assistant-and-phone-alerts). It can be ransomware, a folder deleted by mistake, or nothing at all. Files that you have just left out of the job do not count.

Backups go on, but none of that job's old backups are deleted until you choose **This is fine**. That is on the server's page, or on the client's page under **Jobs** for an encrypted job. Choose **See what changed** first.

### Is the backup any good?

- **Test restores.** After a backup, once a week, the client reads up to 20 random files back from the server and compares them with the originals. The result is shown under **Jobs**, and a failed test is a problem that you are alerted about. **Test a restore** does it now. It samples, so it is no replacement for trying a real restore once.
- **Disk checks.** The server reads what it stores again, a little each day, and gets through everything in about 30 days. It can tell if encrypted data is damaged without the key. Files in normal folders are compared with how they were when the server first read them, so damage from before that is not found. See **Storage** on the server's page.

If damage is found, the disk may be failing. Move to another disk, and make new backups there.

### What should I leave out?

When you add or edit a job, choose **Suggest things to leave out**. It looks for caches, downloaded packages, thumbnails and the like, and shows how big they are. Nothing is left out until you choose **Leave these out** and save the job.

### Limit the speed

Open **Settings** on the client and set a **Speed limit**, always or only between two times. It covers everything the client sends to the server, for all kinds of backup.

### Databases

Copying the files of a database while a program uses it can give a copy that does not open. With **Make safe copies of databases first** on a job, which is on for new jobs, BackUpHub makes a proper copy of each one before the backup:

- **SQLite** databases in the job's folders, with names that end in `.db`, `.db3`, `.sqlite` or `.sqlite3`.
- **PostgreSQL, MySQL and MariaDB** servers that run in Docker on this machine, wherever their files are. Turn this on under **Settings**, in **Databases in Docker**. It runs the database's own export program in the container, with the password the container already has. Using Docker is as powerful as being the administrator of the machine, so it is off until you allow it.

The copies are in the backup under `data/exports` in BackUpHub's own folder, such as `/home/me/backuphub/data/exports`. They also take up room there, on the client's own disk. If a database cannot be copied, the backup still runs and ends with a warning.

To put one back, restore the file and stop the program that uses it. For SQLite, replace the database with the copy, and delete any files beside it that end in `-wal` or `-shm`. For the others, load the `.sql` file into the running container:

```bash
docker exec -i CONTAINER sh -c 'mariadb -u root -p"$MARIADB_ROOT_PASSWORD"' < CONTAINER.sql   # or mysql, with MYSQL_ROOT_PASSWORD
docker exec -i CONTAINER sh -c 'psql -U "${POSTGRES_USER:-postgres}" -d postgres' < CONTAINER.sql
```

### Delete left-out files from old backups

Leaving something out of a job only affects new backups. Older ones keep those files, and so does the trash can, because to BackUpHub they look deleted. To remove them there too:

1. Leave them out of the job first, under **Edit**, or the next backup adds them again.
2. On the server's page, open **Clients** and choose **Clean up**, then **Delete left-out files** beside the job. It suggests the patterns that the job leaves out now.
3. Choose **Show what would be deleted** and read the list.
4. Choose **Delete these for good**. This cannot be undone.

This works for compact and readable backups. The server cannot open encrypted ones.

**Leave out** patterns are one per line. A name such as `node_modules` or `*.tmp` matches anywhere, and a path such as `/home/me/.cache` matches only there.

### Read a file without restoring it

Click a file, then **Open**. Its older versions have **Open** too. It opens in a new tab if a browser can show it: PDFs, pictures, video, audio, web pages, text, logs, settings and code. Web pages from a backup are shown without their scripts or linked files. Video and sound play from the start, and you may not be able to skip ahead. Office documents have to be downloaded.

### Compact, encrypted or readable?

| | Compact | Encrypted | Readable |
|---|---|---|---|
| Best for | Your own server | A server you do not fully control | Files you want to open without BackUpHub |
| A file that changes a little | Only the changed parts | Only the changed parts | The whole file again |
| The same data in several files | Stored once | Stored once | Stored each time, except on Btrfs and XFS |
| Compressed | Yes | Yes | On Btrfs, and on ZFS if you turn it on |
| On the server's disk | Needs BackUpHub or restic, but no key | Unreadable without the recovery key | Normal files in `readable/MACHINE/JOB/DATE/` |
| Browse on the server's page | With just the server login | With the recovery key, every time | With just the server login |

All are encrypted on the way to the server. New jobs are compact unless you choose otherwise. Photos, music and video are already compressed, so they only get smaller where the same file is kept twice.

**Compact backups have no password**, so they are as private as normal files: anyone who can use the server or its disk can open them. Data is shared between all of one machine's compact jobs, but not between machines.

For readable backups, the server's disk needs a Linux filesystem such as ext4, Btrfs or ZFS. Before a readable backup starts, the server checks that it fits.

**To change a readable job to compact**, choose **Edit** and set **Storage** to **Compact**. New backups are then compact, and the older ones stay in normal folders. To move those too, open **Clients** on the server's page and choose **Clean up**, then **Copy to compact storage**. The disk needs room for both for a while. Open some files from the copy to check it, then choose **Delete normal folders**. It first checks that every one of them has a compact copy.

**To unencrypt a job later**, choose **Edit** and set **Storage** to **Readable, on the server**. New backups are then readable. Leave **Also unencrypt the backups already made** ticked to turn the older ones into dated folders too. This happens on the server at the start of the next backup, needs room for a full copy, and sends the recovery key to the server for that one use. The encrypted copies stay until you delete them: on the server's page, open the client with its recovery key and choose **Delete encrypted backups**. A client can never delete them.

Then add your bigger folders. The first backup copies everything, and later ones send only changes. A backup missed because the machine was off runs when it is back on.

### Cloud storage

A client can also send encrypted backups to a storage company, so that they survive a fire or a theft. This needs no backup server, but one at home is faster and free to restore from, so the best setup is a job for each.

1. At your provider, make a **private bucket**, and a key that may only read and write that bucket. For Backblaze B2, copy the **Endpoint** shown with the bucket and make an **application key**.
2. On the client, open **Settings**, then **Cloud storage**, and enter them. Use a different **Folder in the bucket** for each machine.
3. Save the recovery key that is shown somewhere off this machine.
4. Add a job, or edit one, and choose **Encrypted, in cloud storage**.

Good to know:

- Everything is encrypted before it leaves, and the company cannot read names or contents.
- Old backups are deleted by this client, once a day at most, with the numbers under **Old backups** in **Cloud storage**. **Keep forever** works too.
- **The client holds a key that can delete these backups.** Unlike with a BackUpHub server, someone who breaks into the client could delete them. If your provider offers it, turn on versioning for the bucket, so that deleted data can be brought back for a while.
- You pay the provider for space, and some charge for downloads. Test restores and searches download a little.
- A **Speed limit** covers the cloud too.
- **If the machine is lost**, install the client on a new one and enter the same bucket and folder under **Open the backups of a machine that was lost**, with its recovery key. Without BackUpHub, any [restic](https://restic.net) can open them.

### Remote clients

If a client and its server are on different networks, connect both to [Tailscale](https://tailscale.com). It is built in, so there is nothing else to install, and no router ports to open. Check that Tailscale's free plan suits your use.

1. **Limit what clients can reach.** Do this once per Tailscale account, before connecting a client. In the access controls of the Tailscale console, add:

   ```json
   "tagOwners": {
     "tag:backuphub-server": ["autogroup:admin"],
     "tag:backuphub-client": ["autogroup:admin"]
   },
   "grants": [
     {"src": ["tag:backuphub-client"], "dst": ["tag:backuphub-server"], "ip": ["tcp:8443", "tcp:8200"]}
   ],
   ```

   A new account also has a rule that lets every device reach every other. In that rule, change the `src` from `"*"` to `"autogroup:member"`. Otherwise clients can reach all your devices.
2. **Connect the server.** On Tailscale's [Keys page](https://console.tailscale.com/admin/settings/keys), generate an auth key with the tag `tag:backuphub-server`. Leave **Reusable** and **Ephemeral** off. Paste it into the server's page under **Remote access**.
3. **Connect the client** the same way, with a new key that has the tag `tag:backuphub-client`.
4. **Pair** as usual. Pairing codes made after step 2 work from anywhere.

Clients that are already paired do not need to pair again. Connect both machines while they can still reach each other, and the client learns the server's Tailscale address by itself. It connects directly when it can, and through Tailscale when it cannot, so you can move the server to another place later.

The server still needs an address under **Storage**, even if every client is remote.

### Windows and Mac

A Windows PC or a Mac with an Intel chip can be a client, without Docker. The server still has to run on Linux.

**Macs with an Apple chip (M1 and later) do not work yet.** That version is written but has not passed its tests. To see which chip yours has, open the Apple menu and **About This Mac**.

Download the installer from the [newest release](https://github.com/jezzabronz/BackUpHub/releases/latest) and open it:

- **Windows 10 or 11:** `BackUpHub-Setup.exe`. Windows may say that it protected your PC, as the program is not signed. Choose **More info**, then **Run anyway**.
- **Mac with an Intel chip:** `BackUpHub-mac-intel.pkg`. macOS blocks it at first, as it is not signed. Open **System Settings**, **Privacy & Security**, and choose **Open Anyway**.

BackUpHub opens in its own window with the setup code filled in. Choose a password, and pair it as usual.

**On a Mac, let it read your files:** open **System Settings**, **Privacy & Security**, **Full Disk Access**, and add `/usr/local/backuphub/backuphub` and `/usr/local/backuphub/_internal/restic` (press Cmd+Shift+G to type a path). Without this, a Mac hides folders such as Documents and Photos from it.

The icon near the clock, or in the menu bar on a Mac, shows how the backups are: green is fine, blue is backing up, red needs a look. Its menu opens the window and starts a backup, and it tells you when something goes wrong. Backups run in the background from when the computer starts, whether or not the window or the icon is there. One that was missed while the computer was off or asleep starts when it is back on.

- The window, and `https://localhost:8443` in a browser, only work on the computer itself.
- Anyone who uses the computer can see whether backups are fine and start one. Everything else needs the password.
- Use **Compact**, **Encrypted** or **cloud storage**. Normal dated folders are only for Linux clients.
- On Windows, files that are in use are read from a snapshot of the disk, so open documents and mailboxes are included.
- Restored files go to `C:\ProgramData\BackUpHub\targets\restored`, or `/Library/Application Support/BackUpHub/targets/restored` on a Mac. Only administrators can open that folder.
- Away from home, install the normal Tailscale app on the computer. See [Remote clients](#remote-clients) for the server.
- To update, download the new installer and open it. The settings are kept.
- To remove it, use **Installed apps** on Windows, or run `sudo bash /usr/local/backuphub/uninstall.sh` on a Mac. The backups and settings are kept.

### Server and client on one machine

One machine can store backups for others and also back up to another server. Use this to keep a second copy of your backups somewhere else, or to have two machines back each other up.

Choose **Both** when you set it up, or use the button under **Settings** later. What was there first keeps its page on port 8443, its login and its settings. The new page is on port 8444 and starts with the same password. Each page links to the other. Connect each one to Home Assistant, and to Tailscale if you use it, separately.

### Copy a server's backups to another server

1. Set the machine up as a server and a client, as above.
2. On its **client** page, pair it with the other server.
3. Under **Jobs**, in **Copy this server's backups to the other server**, choose a schedule and **Save copy job**.

It sends the newest backup of every job, and new jobs are included by themselves. The other server keeps its own dated history and trash can of them, so you can thin and restore them there as usual. They end in "(server copy)".

- **Readable backups are readable on the other server too.** Compact and encrypted ones are copied as they are. To open one from the copy, download its newest dated folder and use it as a [restic repository](#if-a-machine-dies) with the original client's recovery key. A compact one needs no key, only restic's `--insecure-no-password` option.
- Copies are never copied again, so two servers can safely copy to each other.
- An encrypted backup that is running during the copy may be incomplete in that copy. The next copy completes it, so choose a time when no backups run.

### Quotas

A quota limits how much of the server's disk one client may use. Set it when you add the client, or later with **Quota and privacy** on its card, under **Clients** on the server's page. Leave it blank for no limit.

- The client sees its own quota and a graph of its use, and nothing about the server's disk or other clients. Home Assistant shows the quota as that client's backup storage.
- At **90%** the client warns you, on its page and through its own phone alerts.
- At **100%** new backups stop and are reported as failed. Nothing is deleted, and everything can still be restored.

An encrypted backup that reaches the quota part-way stops there. What it had already sent still takes up space.

## 3. Home Assistant and phone alerts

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

1. On the BackUpHub page, open **Settings**, and under **Monitoring and phone alerts** choose **Create connection code** and copy it. The code can only read status.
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
| Test restore failed | Files did not come back from a backup as they should |
| Unusual change | Far more files than usual changed or disappeared |
| Damaged data | The server's disk gave back something else than was stored |
| Client missing | The server has not heard from it for 10 minutes (add the server to get this) |
| Storage low | The server's disk is 85% full. Change it under **Settings** on the server's page |
| Quota nearly full, or full | 90% and 100% of the client's [quota](#quotas) |
| Tailscale not connected | For 10 minutes, if this machine uses it. Also 14 days before its login ends, if its key had no tag |
| Storage service stopped | It is restarted automatically. You hear about it if it stays down |
| BackUpHub unreachable | Home Assistant could not read it 5 times in a row, about 5 minutes |

### Entities

| Entity | Meaning |
|---|---|
| Backup problem | On if anything above is wrong. Its `summary` attribute says what |
| Backup server / *client* connection | Whether the other machine is connected |
| Backup storage used / free | The server's backup disk, or the client's quota if it has one |
| *Job* status | Never run, running, OK, some files skipped, or failed |
| *Job* last good backup | When it last worked |

New jobs appear by themselves.

The BackUpHub icon needs Home Assistant 2026.3 or newer, and appears once the integration is installed and Home Assistant has restarted. Everything else works on older versions.

### Email and ntfy, without Home Assistant

Open **Settings** and fill in **Email and ntfy alerts**. Each machine sends its own, so set it up on the server at least: it notices when a client has gone silent.

- **ntfy** is a free app for phone alerts. Make up a long, random topic name, subscribe to it in the app, and enter its address, such as `https://ntfy.sh/a-long-secret-name`. Anyone who knows the name can read the messages. You can also use your own ntfy server.
- **Email** needs a mail server, and usually an app password from your email provider.

You get a message when a problem has lasted for a minute or so, again each day while it lasts, and once it is fixed. **A summary every week** lists each job and its last good backup, so silence does not have to mean that all is well. Messages contain the names of machines and jobs, and can contain file names.

### Other monitoring tools

`GET https://ADDRESS:8443/api/monitor` returns the same status as JSON, with the header `Authorization: Bearer TOKEN`. The token is the `t` value inside the connection code, which is URL-safe base64 of a small JSON object.

## Backups for a friend

Your friend runs their own client, with their own password and recovery key. Nobody shares a login.

1. On your server, connect to Tailscale and set the access rules, as in [Remote clients](#remote-clients). Make a key with the tag `tag:backuphub-client`.
2. Add a client with a quota, and tick **Only accept encrypted backups**. The server then refuses anything it could read.
3. Send your friend the Tailscale key and the pairing code privately. They need no Tailscale account.
4. They install BackUpHub, choose **Back up this machine**, then **On another network**, and paste both.

You see their machine and job names, times, results and space used, but not their files or file names. They see only their own backups. Agree what happens to the backups if either of you stops.

## If a machine dies

Open the server's page and choose **Recovery**. In short:

- **A few files:** open **Clients**, choose **Browse** beside **Encrypted backups**, enter the recovery key and download them.
- **Everything, to a disk or share:** mount it on the server under `/mnt`, then use **Restore everything**.
- **Put the whole Linux machine back on an empty disk:** see [The rescue stick](#the-rescue-stick).
- **A new machine:** install the client on it, choose **Replace this machine** on the server, and pair it using that code and the recovery key.
- **The server's system disk died:** install BackUpHub again, choose **Store backups for other machines**, and pick the same disk and folder. Existing backups are found automatically.
- **Without BackUpHub:** readable backups are normal folders under `readable` in the storage folder. Encrypted ones are ordinary restic repositories, and the recovery key is the password. Compact ones are in the folders that end in `-compact`. They have no password, so add `--insecure-no-password` to each restic command (version 0.17 or newer), and use `latest` in place of `latest:/host`.

```bash
sudo restic -r /path/to/backup-disk/backuphub/CLIENT_ID snapshots
sudo restic -r /path/to/backup-disk/backuphub/CLIENT_ID restore latest:/host --target /mnt/recovery
```

`latest` is the newest backup of any job. With several jobs, use an ID from the `snapshots` list instead.

### The rescue stick

It puts a whole Linux machine, with its system, programs, settings and files, on a new disk, without installing Linux first. This only works if you made a whole-machine backup before.

**Prepare now:**

1. On the client, choose **Add a job**, **Encrypted** or **Compact**, and then **Whole machine**. It picks the whole system and leaves out what is made again by itself, such as Docker's images. Other disks are left out too, so give them a job of their own.
2. Save the recovery key somewhere else.
3. Download `backuphub-rescue.iso` from the [newest release](https://github.com/jezzabronz/BackUpHub/releases/latest). Put it on a USB stick with [balenaEtcher](https://etcher.balena.io) or Rufus (choose **DD image** if it asks). This deletes what is on the stick.

**When the machine is lost:**

1. Connect the machine to your router with a cable, and start it from the stick. Turn off **Secure Boot** in its settings first, as the stick is not signed.
2. The screen shows an address and a setup code. Open the address on another computer or a phone.
3. Connect it to your backups. On the server's page, choose **Replace this machine** beside the lost one, and paste the code together with the recovery key. For cloud storage, open **Settings**, then **Cloud storage**.
4. Choose the date and the disk, and type `ERASE`. Nothing on any disk is changed before that.
5. Choose **Restart** and take the stick out. Then pair the machine with the server once more, with a new code from **Replace this machine**.

- The new disk gets one ext4 partition, whatever the old one had. Old RAID, LVM, ZFS and disk encryption are not made again. The disk can be smaller than the old one if everything fits.
- Disks that are not connected no longer stop the machine from starting.
- It starts with new (UEFI) and old (BIOS) firmware. Keep Secure Boot off.
- It is for ordinary PCs and servers (amd64) that start with GRUB and keep their kernel in `/boot`, such as Debian and Ubuntu. Only Debian is tested, in a virtual machine, so try yours on a spare disk before you need it.
- Docker fetches its images again when you start your containers with `docker compose up -d`. Their volumes are restored.
- Databases that were in use are restored as they were at that moment. See [Databases](#databases) for safe copies.

## Updating

```bash
cd ~/backuphub
docker compose pull
docker compose up -d
```

HACS shows integration updates separately. Settings and backups are kept.

### Use another version

To go back to an earlier version, put its number in `~/backuphub/.env`, such as `BACKUPHUB_VERSION=0.14.0`, then run `docker compose up -d`. Remove the line to get the newest again. Versions from 0.14.0 on can be chosen. Keep a copy of `data` before you go back.

### From version 0.8 or older

Your old `docker-compose.yml` still works, but it says what the machine does, so the web page cannot change it. To move to the new one, which is the same for every machine:

```bash
cd ~/backuphub
cp docker-compose.yml docker-compose.yml.old
curl -fsSL -o docker-compose.yml https://raw.githubusercontent.com/jezzabronz/BackUpHub/main/docker-compose.yml
docker compose up -d
```

It sees what the machine already does, and keeps its jobs, login, pairing and backups. Leave `.env` as it is: a server needs the `STORAGE_PATH` in it. If you changed ports or added folders in the old file, move those changes over first. Ports 8444 and 8200 must be free, or changed in `.env`.

## Settings

Everything is set in the web pages except these, which go in `~/backuphub/.env`:

| Name | Meaning |
|---|---|
| `STORAGE_PATH` | A folder for backups on a disk that is not under `/mnt` or `/media` |
| `HUB_PORT` | Port of the web page, 8443 if left out. Choose it before pairing |
| `HUB_SECOND_PORT` | Port of the second web page, 8444 if left out |
| `BACKUPHUB_VERSION` | The version to run, the newest if left out |
| `HUB_STORE_PORT` | Port for backup data, 8200 if left out. Choose it before pairing |

Restores can go to `~/backuphub/restore`, or to anything under `/mnt` or `/media`. To offer another place, add a line under `volumes` such as `- /path/to/disk:/targets/mydisk`.

`~/backuphub/data` holds the settings, logins and keys. Keep it private.

## Troubleshooting

| Problem | Try |
|---|---|
| "The backup disk is missing" | Mount the disk again, then `docker compose restart` |
| Lost the setup code | `docker compose logs` |
| Forgot the web password | `docker compose down`, `sudo rm data/auth.db`, `docker compose up -d`, then use the new setup code from the log. Backups are not affected |
| Lost the phone with the sign-in codes | Use a spare code. Without one, do the same as for a forgotten password |
| Pairing cannot reach the server | Check the saved address, and that a firewall allows ports 8443 and 8200 |
| Tailscale says connected, but the server cannot be reached | Check the tags of both machines and the access rules under [Remote clients](#remote-clients) |
| A port is already in use | Set another one in `.env`, as under [Settings](#settings), before pairing |
| Schedule runs at the wrong hour | It uses the machine's own clock and time zone. The time is shown beside the schedule |
| Home Assistant says the code belongs to a different machine | Check the address. If `data` was deleted, make a new code |

## Security

- Traffic is encrypted with TLS. Pairing and monitoring codes include the machine's certificate fingerprint, so an impostor is rejected.
- Files in encrypted jobs are encrypted on the client. Compact and readable backups can be opened by anyone who can use the server or its disk. For encrypted ones, the server only sees the key if you enter it there to browse. It asks every time, keeps the key in memory for that browser only, and locks the backups again when you leave them, sign out, or do nothing for 30 minutes.
- The client cannot overwrite backups on the server, and can only delete old encrypted ones after the server has made a [safety copy](#old-backups). Someone with root on the server can still delete them, but not read encrypted ones.
- The client stores its recovery key, so anyone with root on the client, or its web password, can read its backups.

- With **Databases in Docker** turned on, someone who breaks into BackUpHub on that machine could control all of its containers.
- The server never sees the file names of encrypted jobs. Their errors only say to look on the client's own page.

- **Two-step sign-in**, under **Settings**, asks for a code from an authenticator app as well as the password. Each code works once, and wrong ones slow down further tries.
- Passwords for email and ntfy are stored in `data`, and are not shown on the page again.

## Development

```bash
git clone https://github.com/jezzabronz/BackUpHub.git && cd BackUpHub
docker build -t backuphub:dev .
tests/run.sh        # app tests, in parallel
tests/ui.sh /tmp    # both web pages in a real browser; saves screenshots
tests/disks.sh      # sharing and compression on Btrfs and XFS; needs --privileged
tests/databases.sh  # safe copies of real databases in throwaway containers
tests/ha.sh         # integration and alerts in a throwaway Home Assistant
tests/tailnet.sh    # remote clients, with a throwaway Tailscale control server
python tests/native_check.py PROGRAM  # the packed client, on Windows or a Mac, after native/build.py
tests/rescue.sh     # backs up, loses and restores a whole machine in virtual machines, with the real stick
tests/install.sh    # the real docker-compose.yml; only where BackUpHub is not installed
```

## Licence

[GPL-3.0](LICENSE). Not affiliated with any other hub.

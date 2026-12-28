# Put it on your own server
You do not need this. The app runs fully on your computer. Host it when you want to open it from a phone or another laptop, or keep a model running.
**Status:** the files are ready and the app was tested behind a login with the same settings. The container images were not built where this was written, and nothing has been deployed.

## What goes where
| Part | Place | Why |
|---|---|---|
| App, decks, database | Oracle server | It needs a disk that stays, and jobs that run for minutes |
| Language model (optional) | Same server, or your laptop | Never open to the internet |
| Public front page (optional) | Vercel | A plain page with a link. No deal data |

**Why the app is not on Vercel.** Vercel runs short jobs and keeps no files between them, so the database, decks and slide pictures would be lost. Its free plan is also for
personal, non-commercial use. A fund using it needs a paid plan, or simply no Vercel page: the Oracle server works alone.

## What Oracle gives for free
Checked 2026-12-22. Check again before you start: these limits were halved in June 2026, and some Oracle pages still show the old ones.
- One Arm server with 2 cores and 12 GB of memory, and 200 GB of disk. That fits the app and one small model.
- Free servers are often "out of capacity". Try again at another hour. You cannot change your home region later.
- Oracle can take back a server that sits idle, and switches off servers above the limit. **Keep backups somewhere else.**
- A card may be asked for to prove who you are. Stay on the free account and pick only what is marked "Always Free".

## Steps
You need an Oracle account, a domain or free subdomain (for example from DuckDNS), and about an hour.

1. **Make the server.** Oracle console, Compute, Create instance. Ubuntu, shape `VM.Standard.A1.Flex`, 2 OCPU, 12 GB, boot disk 100 GB. Save the SSH key.
2. **Open the web ports.** In the server's subnet security list, allow TCP 80 and 443 from anywhere. Keep 22 to your own address if you can. Oracle's Ubuntu also has its own firewall:
   ```
   sudo iptables -I INPUT 5 -p tcp -m multiport --dports 80,443 -j ACCEPT && sudo netfilter-persistent save
   ```
3. **Point your domain** at the server's public address (an A record).
4. **Install Docker** with the steps for Ubuntu on docs.docker.com, then copy this project to `/opt/vc-agent`.
5. **Make a password** on your computer: `.venv\Scripts\vc.exe password`. It prints one line. The password itself is not saved.
6. **Fill in the settings:**
   ```
   cd /opt/vc-agent && cp deploy/.env.example deploy/.env && chmod 600 deploy/.env && nano deploy/.env
   ```
7. **Start it:**
   ```
   docker compose -f deploy/compose.yaml --env-file deploy/.env up -d --build
   ```
   Open `https://your-domain` and sign in. The HTTPS certificate is made and renewed by itself.

## Add a model
```
docker compose -f deploy/compose.yaml --env-file deploy/.env --profile model up -d
docker compose -f deploy/compose.yaml --env-file deploy/.env exec model ollama pull qwen3.5:4b
```
Set `VC_MODEL=qwen3.5:4b` in `deploy/.env` and run the first command again. **Settings** in the app shows whether it is ready.

The model finds figures the rules missed, improves the wording of the memo and writes short answers in search. It never does the sums. A quote that is not on the slide, or a number
that is not in the evidence, is thrown away. Two free cores are slow, so expect minutes, not seconds. Not measured yet on a real server.

**App on your laptop, model on the server.** The safest link is a private network such as Tailscale: open the model's port only there and type `http://100.x.y.z:11434` in Settings.
Ollama has no password of its own, so never open port 11434 to the internet. Over the internet, put HTTPS and a key in front of it. The app refuses plain `http` to a public address and
known commercial AI services.

## Back up
```
sudo mkdir -p /opt/backups && /opt/vc-agent/deploy/backup.sh /opt/backups
```
Add it to cron for every night (the line is in the script) and copy the file off the server each week. It holds your decks, so keep it encrypted.

**Restore:** stop the app, unpack the file into the data volume, rename `backup.db` to `vc.db`, start again. Try this once before you rely on it.

## Move what is on your laptop
Stop the app. Copy `vc.db`, `files` and `inbox` from the `vc-data` folder in your user folder into the server's data volume:
```
docker compose -f deploy/compose.yaml --env-file deploy/.env cp vc-data/. app:/data/
docker compose -f deploy/compose.yaml --env-file deploy/.env exec -u root app chown -R vc /data
```

## Front page on Vercel
Edit the address in `deploy/vercel/index.html`, then in vercel.com choose Add New, Project, and set the root folder to `deploy/vercel`. No build step.

## Before you load real decks
- [ ] A long password that you use nowhere else
- [ ] `https://your-domain` works and a private window asks for the password
- [ ] `http://server-address:8765` and `:11434` do not open
- [ ] One backup made, copied away and restored once
- [ ] The NDA or founder's marking on each deck allows a cloud server. Many say "confidential"; ask if unsure
- [ ] The server's disk and your Oracle account are protected: turn on two-step sign-in

There is one password for one person. Separate users and roles for a whole fund are not built yet.

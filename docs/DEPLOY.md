# Running a server

For yourself, on one computer, nothing but Python 3.10 or newer is needed:

```bash
python3 -m tet4server --db tet4.db
```

```bash
python3 tools/client.py --server 127.0.0.1 --insecure
```

The rest of this page puts a server on the internet: a Linux computer with a public address, 512 MB
of memory, and a domain name that leads to it (here `tetris.example.org` and 203.0.113.5). The
commands are for Debian or Ubuntu, as root.

## Install

```bash
apt-get update && apt-get install -y python3 git certbot sqlite3 ufw
```

```bash
useradd --system --home-dir /var/lib/tet4 --create-home --shell /usr/sbin/nologin tet4
```

```bash
git clone https://github.com/pie27182/tet4-server.git /opt/tet4-server
```

## Certificate

Passwords go to the account service, through TLS. Get a certificate (port 80 has to be free):

```bash
certbot certonly --standalone -d tetris.example.org
```

Give the server a copy, now and after every renewal:

```bash
cat > /etc/letsencrypt/renewal-hooks/deploy/tet4.sh <<'END'
#!/bin/sh
install -d -o tet4 -m 700 /var/lib/tet4/tls
install -o tet4 -m 600 /etc/letsencrypt/live/tetris.example.org/fullchain.pem /var/lib/tet4/tls/
install -o tet4 -m 600 /etc/letsencrypt/live/tetris.example.org/privkey.pem /var/lib/tet4/tls/
systemctl try-restart tet4
END
chmod +x /etc/letsencrypt/renewal-hooks/deploy/tet4.sh && /etc/letsencrypt/renewal-hooks/deploy/tet4.sh
```

## Service

`--public-host` is the address that players are sent to for the lobby and the rooms.

```bash
cat > /etc/systemd/system/tet4.service <<'END'
[Unit]
Description=Tet4 server
After=network-online.target
Wants=network-online.target

[Service]
User=tet4
WorkingDirectory=/opt/tet4-server
ExecStart=/usr/bin/python3 -m tet4server --host 0.0.0.0 --public-host 203.0.113.5 \
    --db /var/lib/tet4/tet4.db \
    --tls-cert /var/lib/tet4/tls/fullchain.pem --tls-key /var/lib/tet4/tls/privkey.pem
Restart=on-failure
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadWritePaths=/var/lib/tet4
LimitNOFILE=65536

[Install]
WantedBy=multi-user.target
END
systemctl daemon-reload && systemctl enable --now tet4
```

| Port (TCP) | |
|---|---|
| 10455 | accounts, for the launcher |
| 15000 | the directory of channels |
| 15001, 15002 | the first channel; 15003 and 15004 the second, and so on |
| 8080 | browsers, with `--web`, whatever the channel |

```bash
ufw allow OpenSSH && ufw allow 10455,15000:15002/tcp && ufw enable
```

```bash
journalctl -u tet4 -n 20
```

should end with `ready on 0.0.0.0`.

**Browsers.** With `--web SITE` they can play, too: SITE is the `site` folder of the
[browser client](https://github.com/pie27182/tet4-online-web-client). Everything of theirs goes through
one port, `--web-port`, which has to be open in the firewall. For an address without a number take 443
with a certificate, or 80; below 1024 the service needs `AmbientCapabilities=CAP_NET_BIND_SERVICE`.
A web server in front of it works, too, if it passes WebSockets on and says in `X-Forwarded-For` for
whom it asks. This is all of it for [Caddy](https://caddyserver.com), which gets a certificate by itself:

```
play.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

**Channels.** One holds 300 players. Players in different channels do not see each other, and the game
chooses for them, partly by chance: add channels only when one gets full. `--channels 4` makes four, a
process each, and needs the ports up to 15008.

## Players

They need the original game and the launcher ([README](../README.md)), and enter your server's address
in it. To have it filled in, change `DEFAULT_SERVER` in `tools/client.py` and publish a launcher of
your own (README, "Releases").

## Upkeep

**Update.** A database of version 0.1.6 or older is taken over at the first start; the old file stays
beside it as `tet4.db.old`.

```bash
git -C /opt/tet4-server pull && systemctl restart tet4
```

A restart ends the running games, without a loss for anybody. The players are told, have ten seconds to
go, and start the game anew. **Announce it before** by a notice, which everyone online sees within five
seconds; it runs three times through the field above the list of rooms:

```bash
sqlite3 /var/lib/tet4/tet4.db "INSERT INTO notices (text) VALUES ('The server restarts at 22:00.')"
```

**Back up**, while the server runs:

```bash
sqlite3 /var/lib/tet4/tet4.db ".backup /var/lib/tet4/backup-$(date +%F).db"
```

**Read the players' reports** (신고):

```bash
sqlite3 -box /var/lib/tet4/tet4.db "SELECT datetime(time, 'unixepoch') AS day, reporter, reported, reason, chat FROM reports ORDER BY time DESC LIMIT 20"
```

**Change something of a player**, while it is offline. For example the gender, by which the shop sells
some emblems and titles:

```bash
sqlite3 /var/lib/tet4/tet4.db "UPDATE players SET gender = 'F' WHERE account = 'alice'"
```

## Good to know

- Passwords are kept as scrypt hashes. After ten failed logins in a minute an address has to wait.
- The game's own encryption has no secret: whoever listens on the network can read what players do,
  and the ticket of a login. It is good for 12 hours and for that account only.
- `--log-level DEBUG` shows every message. All other numbers are in
  [`settings.py`](../tet4server/settings.py).
- [`tools/loadtest.py`](../tools/loadtest.py) tells how many players your computer can take.

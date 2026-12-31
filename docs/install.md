# Install

fig runs as one container. These steps are for an Alpine host with OpenRC. The
image is built for amd64.

> **Set `FIG_ALLOWED_HOSTS` to every name and address you will type**: the home
> one and, if you use it, the tunnel's host name. A missing one is the most
> common mistake. The browser shows
> `{"error":{"code":"bad_request","message":"This request is not allowed"}}` with
> status 400, and `docker compose logs fig` says
> `the Host header is not one of FIG_ALLOWED_HOSTS`.

## 1. Docker

```sh
apk add docker docker-cli-compose git vim curl
rc-update add docker default
rc-service docker start
```

## 2. The library, read only

Do one of the two. First make the mount point with no permissions, so that fig
reports the library as unavailable, not as empty, when nothing is mounted there:

```sh
mkdir -p /mnt/music
chmod 000 /mnt/music
```

### NFS mount

```sh
apk add nfs-utils
vim /etc/fstab
```

```fstab
192.0.2.10:/export/music  /mnt/music  nfs4  ro,_netdev,soft,timeo=100  0  0
```

```sh
rc-update add netmount default
rc-service netmount start
grep /mnt/music /proc/mounts     # one line, with ro in its options
```

### Bind mount, for music on this machine

```sh
vim /etc/fstab
```

```fstab
/srv/media/music  /mnt/music  none  bind,ro,nofail  0  0
```

```sh
mount /mnt/music
grep /mnt/music /proc/mounts     # one line
```

The compose file mounts the library read only whatever the host does.

### When the share is late at boot

Make Docker start after the network mounts. Add this line with
`vim /etc/conf.d/docker`:

```sh
rc_after="netmount"
```

If the share is still not there, fig starts anyway, says the library is
unavailable, and changes nothing: no track is marked missing. A running
container does not see a share that is mounted after it started, so mount it and
then restart:

```sh
mount /mnt/music
docker compose restart fig       # in the deploy folder
```

## 3. Unprivileged LXC containers

Skip this if Docker runs on a VM or on real hardware.

The process in the image runs as user and group 10001. In an unprivileged LXC
container with the usual shift of 100000, **10001 in the container is 110001 on
the LXC host**.

- **The library.** Mount the share on the LXC host, then pass it into the
  container. On Proxmox, for container `<id>`:
  `pct set <id> -mp0 /mnt/music,mp=/mnt/music,ro=1`. Do the `chmod 000` step on
  the host. After a late mount on the host, restart the LXC container.
- **Reading it.** To the host and to an NFS server, fig is user 110001. It does
  not own your music, so folders need `o+rx` and files `o+r`, or the export must
  map users to one that can read them.
- **`/data` in a Docker volume** (the default) needs nothing. Docker gives it to
  10001 inside the container.
- **`/data` in a folder** needs `chown -R 10001:10001 <folder>` in the
  container, which the host shows as 110001. For a folder of the LXC host passed
  in, run `chown -R 110001:110001 <folder>` on the host.

Docker inside an unprivileged LXC container also needs nesting turned on. On
Proxmox: `pct set <id> -features nesting=1,keyctl=1`, then restart it.

**Memory limits.** Docker in an LXC container often cannot set them. fig then
does not start, and `docker compose up` ends with
`openat2 /sys/fs/cgroup/docker/.../memory.max: no such file or directory`. Leave
the limits out with a file of your own, in the `deploy` folder:

```sh
vim compose.override.yaml
```

```yaml
services:
  fig:
    mem_limit: !reset null
  fig-mcp:
    mem_limit: !reset null
```

```sh
docker compose config | grep mem_limit      # nothing
docker compose up -d --wait
```

Compose reads this file by itself, and git does not track it, so it stays when
you update. fig can then use as much memory as the LXC container has. The other
protections stay. Docker's warning about swap limits needs nothing.

## 4. Settings and start

```sh
git clone https://github.com/SDNick484/fig.git
cd fig
git checkout v0.5.0              # the newest release tag
cd deploy
cp fig.env.example fig.env
ln -s fig.env .env               # Compose reads the address and folders here
vim fig.env
docker compose pull
docker compose up -d --wait
```

To build the image yourself, run this in `deploy` in place of the pull:
`docker build -t "$(docker compose config --images)" ..`

`--wait` returns after about 30 seconds, when the health check passes.

## 5. Check it

With `FIG_BIND_ADDRESS` set to one LAN address, use it in place of `127.0.0.1`
here, and keep it in `FIG_ALLOWED_HOSTS`.

```sh
docker compose ps                                  # healthy
curl -s http://127.0.0.1:8080/api/health           # database ok, library ok
docker compose exec fig ls /music                  # your folders
docker compose exec fig find /music ! -perm -004   # nothing, or explained by ACLs or export mapping
curl -si -H 'Host: wrong.example.com' http://127.0.0.1:8080/ | head -n 1   # 400
docker compose logs fig
```

Then open `http://192.0.2.20:8080`, with your own address, from another device.

The health answer says `unavailable` when `/music` cannot be listed. An empty
folder that can be read counts as `ok`, so look at `ls /music` too.

**Never expose fig to the internet by port forwarding.** For access away from
home, see [remote access](remote-access.md).

## Internet radio

Radio needs a way out from the container to the stations. It is on unless
`FIG_PROVIDERS_ENABLED` is `false`, which also turns off the other online lookups. See
[internet radio](radio.md) for what it sends and uses, and what it cannot do.

### A security note, if you like

fig refuses every station address that leads to a private address. It cannot know the public
address of your own router, though. Someone who can already use fig could make it send a request
there, whose answer is not shown to them. If your router answers on that address from inside the
house, a firewall rule on the host that keeps fig from it closes this. With Docker, such a rule
goes in the `DOCKER-USER` chain. Remember that the public address can change.

## Claude (MCP)

To ask Claude about your library and your plays, fig has a second container,
`fig-mcp`. It is off unless you turn it on: see [Claude and fig](mcp.md).

## Updating

With ha-deploy on the host, see [fig with ha-deploy](ha-deploy.md#with-docker). Otherwise:

Make a [backup](backup.md) first. Then, in the `deploy` folder:

```sh
git fetch --tags
git checkout v<new version>
docker compose pull
docker compose up -d --wait
curl -s http://127.0.0.1:8080/api/health           # the new version
```

`fig.env` is not tracked, so it stays. Compare it with `fig.env.example` for new
settings. With `COMPOSE_PROFILES=mcp`, the same commands update the
[MCP service](mcp.md) too, to the same version. Database changes apply at startup, after fig copies the database to
`/data/fig.db.bak`. To go back to an older version, check out its tag and
[restore](backup.md#restore) the backup you made: do not assume an older version
can read a newer database.

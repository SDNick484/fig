# Remote access

> **Never expose fig to the internet by port forwarding.** It has no login of its
> own. A request with no Cloudflare header counts as local and is let in, so a
> forwarded port gives everyone your library and profiles.

Two ways work: a Cloudflare Tunnel with Access in front, or Tailscale. At home,
use the LAN address: audio then stays off Cloudflare.

## Cloudflare and audio

Read this before you choose. A tunnel's public host name goes through
Cloudflare's CDN. The
[service-specific terms](https://www.cloudflare.com/service-specific-terms-application-services/)
let Cloudflare limit the CDN for a site that serves "a disproportionate
percentage of pictures, audio files, or other large files" without a paid
service, and its page on
[delivering videos](https://developers.cloudflare.com/fundamentals/reference/policies-compliances/delivering-videos-with-cloudflare/)
applies the terms to tunnel public host names on the Free, Pro, and Business
plans, but not to private network routes. A few listeners at 160 kbps is little
traffic, but the judgment is Cloudflare's. If that is not acceptable, use
[Tailscale](#tailscale).

[Internet radio](radio.md) adds to this. The server fetches the station, and sends it on to you,
so away from home it uses the house's line in both directions: at 128 kbps about 58 MB an hour
each way. Over a public host name, it is audio through Cloudflare's CDN like any other. A proxy
must not buffer the stream. Radio has not been tried through either of the two ways.

## Cloudflare Tunnel and Access

You need a domain on Cloudflare and a `cloudflared` tunnel that already runs.
Menu names below change now and then: the linked pages are current. Create the
Access application **before** the tunnel route, so the name is never open.

### 1. Access application

[Self-hosted public application](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/):
**Zero Trust > Access controls > Applications > Create new application >
Self-hosted and private > Add public hostname**, for `fig.example.com`.

- [Policy](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/):
  Allow, with the email addresses of the people who may listen. No Bypass policy.
  [One-time PIN](https://developers.cloudflare.com/cloudflare-one/integrations/identity-providers/one-time-pin/)
  is enough to sign in.
- [Session duration](https://developers.cloudflare.com/cloudflare-one/access-controls/access-settings/session-management/):
  choose a long one, up to one month, so playback is not interrupted. Set the
  application's **Session Duration** and the global one (**Access controls >
  Access settings**). A duration set on a policy overrides the application's.
- [The AUD tag](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/):
  edit the application, then **Additional settings > Application Audience (AUD)
  Tag**.

### 2. The 401 answer for an expired login

fig sends `X-Requested-With: XMLHttpRequest` on its API calls. Cloudflare's
[session page, under AJAX](https://developers.cloudflare.com/cloudflare-one/access-controls/access-settings/session-management/#ajax)
says Access can be configured to answer such a sub-request with 401, not a
redirect, once the session has expired. If your dashboard offers that option for
the application, turn it on. The page names no switch for it, and **401 Response
for Service Auth policies** is for service tokens, not for this. fig treats a 401
and a redirect to the login page the same: the current track plays on, and a
banner asks you to sign in.

### 3. Tell fig

```sh
vim fig.env
```

```sh
FIG_ALLOWED_HOSTS=localhost,127.0.0.1,192.0.2.20,fig.example.com
FIG_ACCESS_TEAM_DOMAIN=<team>.cloudflareaccess.com
FIG_ACCESS_AUDIENCE=<the AUD tag>
```

```sh
docker compose up -d --wait
```

The team domain is a plain host name. With only one of the two Access settings,
fig does not start, and the log says why. fig fetches the team's keys over HTTPS,
so the container needs a way out.

### 4. Tunnel route

[Publish an application](https://developers.cloudflare.com/tunnel/get-started/#publish-an-application):
**Networking > Tunnels >** your tunnel **> Routes > Add route > Published
application**. Host name `fig.example.com`, service URL `http://localhost:8080`.

`localhost` works when `cloudflared` runs on this machine, as a container in
**host network mode**, and `FIG_BIND_ADDRESS` is `127.0.0.1` or `0.0.0.0`. In
bridge mode, its `localhost` is its own container. If fig is published on one LAN
address, or `cloudflared` runs elsewhere, use `http://192.0.2.20:8080`. Leave the
HTTP Host Header setting empty, so fig sees `fig.example.com`.

### 5. Check it

On the fig host. A request with a Cloudflare header and no token is refused:

```sh
curl -si -H 'Host: fig.example.com' -H 'Cf-Ray: test' http://127.0.0.1:8080/api/health | head -n 1   # 403
```

From outside your network, in a private browser window, open
`https://fig.example.com`: you get the Access sign-in, and then fig.

| You see | Likely cause |
|---|---|
| 400, `This request is not allowed` | The host name is not in `FIG_ALLOWED_HOSTS` |
| 403 after signing in | Wrong or missing team domain or AUD tag. `docker compose logs fig` names the check |
| 503 | fig has never reached the team's keys. Check the domain, DNS, and outbound HTTPS |
| 502 from Cloudflare | The tunnel cannot reach the service URL |

## The MCP service

This is the route for [Claude and fig](mcp.md), and only for it. The same tunnel
serves it, on a host name of its own, with an Access application of its own
([step 3 of that guide](mcp.md#3-make-a-second-access-application), first).
Claude connects from Anthropic's servers, so Tailscale cannot be used for this.

Add the route as in [step 4](#4-tunnel-route) above: host name
`fig-mcp.example.com`, no path, and the HTTP Host Header setting empty. The
service URL depends on how `cloudflared` runs.

### cloudflared in host network mode, or installed on this machine

Service URL: `http://127.0.0.1:8081`. The compose file publishes the port on this
machine only, and nothing else is needed.

### cloudflared in a container with its own network

Its `127.0.0.1` is its own, so it must join fig's network and use the service's
name. Service URL: `http://fig-mcp:8081`. With `cloudflared` as the name of that
container:

```sh
docker network connect fig_default cloudflared
```

That lasts until the container is created anew. To keep it, add the network to
the compose file of `cloudflared`, keeping the networks it already has:

```yaml
services:
  cloudflared:
    networks: [default, fig_default]
networks:
  fig_default:
    external: true
```

A container on that network can reach fig as well as the service. While it is
connected, `docker compose down` in fig cannot remove the network.

A `cloudflared` on another machine cannot reach the service, because the port is
not published to your network.

## Tailscale

Nothing goes through Cloudflare's CDN, and no port is opened. Requests carry no
Cloudflare header, so fig treats them as local: no login beyond your tailnet's
own, and automatic quality sends the original file, also on a mobile network.
Only let people you trust onto the tailnet, and do not use Funnel, which is
public.

```sh
apk add tailscale        # from the community repository
rc-update add tailscale default
rc-service tailscale start
tailscale up
```

In an LXC container, Tailscale also needs `/dev/net/tun` passed in.

### Serve, for fig alone

[Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve)
([command](https://tailscale.com/docs/reference/tailscale-cli/serve)) gives fig
an HTTPS name in your tailnet. HTTPS certificates must be on for the tailnet.
With `FIG_BIND_ADDRESS` at `127.0.0.1` or `0.0.0.0`:

```sh
tailscale serve --bg 8080
tailscale serve status   # shows https://<machine>.<tailnet>.ts.net
```

Add that name, without `https://`, to `FIG_ALLOWED_HOSTS`, and run
`docker compose up -d --wait`.

### Subnet router, for the whole home network

A [subnet router](https://tailscale.com/docs/features/subnet-routers) lets your
devices use the home address unchanged, so `FIG_ALLOWED_HOSTS` needs nothing
new and the browser keeps the same settings and queue as at home. On a machine
that stays on, with `FIG_BIND_ADDRESS` reachable from the LAN:

```sh
echo 'net.ipv4.ip_forward = 1' > /etc/sysctl.d/99-tailscale.conf
rc-update add sysctl boot
rc-service sysctl restart
tailscale set --advertise-routes=192.0.2.0/24
```

Use your own network, then approve the route in the admin console. Linux clients
also need `tailscale set --accept-routes`.

# Claude and fig (MCP)

fig has a second, small container that lets Claude answer questions about your
music: "what did I play most in March?", or "find songs I rated 4 stars and have
not played for a year". This guide is for a fig that already runs behind
Cloudflare Access, as in [remote access](remote-access.md). It is off until you
turn it on.

The guide uses `fig.example.com` for fig and `fig-mcp.example.com` for the
service. Use your own names.

## What Claude can see, and what it cannot do

Each person signs in as themselves, and the email they sign in with picks their
profile.

| Claude can | Claude cannot |
|---|---|
| Search the whole library: titles, artists, albums, genres, and other tags | Get the audio, the covers, or the folders |
| Read your plays, play and skip counts, scores, and ratings | Read another listener's plays, ratings, or playlists |
| Read your saved and smart playlists | Play, pause, or queue anything |
| Save a new playlist, only if you [turn that on](#8-optional-let-claude-save-playlists) | Change, rename, or delete anything, or set a rating |

What a tool answers goes into your conversation with Claude, so it reaches
Anthropic like anything else you type there. Without an email that a profile has,
every tool answers with how to set it, and with no data.

## Before you start

- fig runs as in [install](install.md), and you reach it through a Cloudflare
  Tunnel with Access.
- `FIG_ACCESS_TEAM_DOMAIN` and `FIG_ACCESS_AUDIENCE` are set in `fig.env`.
- Your fig release is newer than 0.1.0, which has no MCP service. Update first,
  as in [updating](install.md#updating). To run a checkout instead, build both
  images yourself, in the `deploy` folder:

  ```sh
  docker build -t "$(docker compose config --images | grep /fig:)" ..
  docker build -f ../mcp/Dockerfile -t "$(docker compose --profile mcp config --images | grep fig-mcp:)" ..
  ```

Every command below runs on the fig host, in the `deploy` folder of the checkout.

## 1. Make the shared secret

fig and the service share a secret, so that fig tells only the service which
profile has an email.

```sh
apk add openssl           # on Alpine, if it is missing
openssl rand -hex 32
```

Copy the line it prints. It goes into `fig.env` in step 4, and nowhere else.
`fig.env` is not tracked by git: never commit the secret.

## 2. Give each profile its email

At home, not through the tunnel, open fig, choose your profile, and in
**Settings** save the address you sign in to Cloudflare Access with, under
**Email for remote sign-in**. Do this for each person who will connect Claude.

## 3. Make a second Access application

The service needs its **own** application, with its own AUD tag. Make it before
the tunnel route, so the name is never open. Menu names change now and then: the
linked pages are current.

1. **Zero Trust > Access controls > Applications > Create new application >
   Self-hosted and private > Add public hostname**
   ([self-hosted application](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/)),
   for `fig-mcp.example.com`, with no path.
2. A policy with the action **Allow** and the email addresses of the people who
   may connect. No Bypass policy, and no Service Auth policy.
3. Turn on
   [Managed OAuth](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/managed-oauth/),
   which is how Claude signs in: edit the application, open **Advanced
   settings**, and turn on **Managed OAuth**.
4. In its settings, add this to **Allowed redirect URIs**, and save. It is the
   [callback address of Claude's apps](https://claude.com/docs/connectors/building/authentication#callback-urls):

   ```text
   https://claude.ai/api/mcp/auth_callback
   ```

5. Copy the **Application Audience (AUD) Tag**, under **Additional settings** of
   this application.

## 4. Settings and start

> **Add `fig` to `FIG_ALLOWED_HOSTS`.** The service calls fig by that name, on
> their private network. Without it, fig answers 400, the service stays
> `unhealthy`, and Claude gets no data.

```sh
vim fig.env
```

Change the first line below so that it keeps your names and ends in `,fig`. Add
or fill in the others:

```sh
FIG_ALLOWED_HOSTS=localhost,127.0.0.1,192.0.2.20,fig.example.com,fig
FIG_MCP_SECRET=<the line from step 1>
FIG_MCP_AUDIENCE=<the AUD tag from step 3>
FIG_MCP_HOST=fig-mcp.example.com
COMPOSE_PROFILES=mcp
```

`COMPOSE_PROFILES=mcp` is what turns the service on. Compose reads it through the
`.env` link from the [install](install.md#4-settings-and-start).

```sh
docker compose pull
docker compose up -d --wait
```

## 5. Check it here

```sh
docker compose ps                        # fig and fig-mcp, both healthy
curl -s http://127.0.0.1:8081/healthz    # {"status": "ok"}
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:8081/mcp    # 403: no sign-in
docker compose logs fig-mcp
```

## 6. Add the tunnel route

Follow [remote access, the MCP service](remote-access.md#the-mcp-service). The
service URL depends on how `cloudflared` runs.

## 7. Connect Claude

On a Free, Pro, or Max plan, at [claude.ai](https://claude.ai)
([custom connectors](https://claude.com/docs/connectors/custom/add-unlisted)):

1. Open **Customize > Connectors**, and choose **Add**, then **Add custom
   connector**.
2. Enter `https://fig-mcp.example.com/mcp`, and a name such as `fig`, then
   **Continue**.
3. Keep what the dialog marks **Detected**. If nothing is, choose **OAuth**, and
   for the OAuth client **Automatic registration (DCR)**.
4. **Add**, then **Connect**, and sign in through Access with the email from
   step 2.

On a Team or Enterprise plan, an Owner adds the connector under **Organization
settings > Connectors**, and each person then connects with their own sign-in.

Then ask: "What did I play last week in fig?"

## 8. Optional: let Claude save playlists

This adds one tool, `create_playlist`. It saves a new playlist in your profile,
which you then open and play in fig.

```sh
vim fig.env              # FIG_MCP_WRITES=playlists
docker compose up -d --wait
```

Start a new chat. If Claude still does not have the tool, disconnect the
connector and connect it again. To go back to reading only, remove the line and
run `docker compose up -d --wait` again.

## Turn it all off

1. In Claude, open **Customize > Connectors**, open the connector's menu, and
   choose **Remove**.
2. In Cloudflare, delete the tunnel route for `fig-mcp.example.com`, and check
   that its DNS record is gone. Then delete the second Access application.
3. If `cloudflared` is a container that you connected to fig's network:
   `docker network disconnect fig_default cloudflared`, and remove the network
   from its own compose file.
4. Stop and remove the container, while the profile is still set:

   ```sh
   docker compose --profile mcp rm --stop --force fig-mcp
   ```

5. `vim fig.env`: remove `COMPOSE_PROFILES`, the `FIG_MCP_` lines, and `fig` from
   `FIG_ALLOWED_HOSTS`.
6. `docker compose up -d --wait`. Without the secret, fig no longer has the route
   that the service used.

Playlists that Claude saved stay until you delete them in fig. To stop only for a
while, run `docker compose stop fig-mcp`.

## When it does not work

| You see | Likely cause |
|---|---|
| `fig-mcp` is `unhealthy`, and its log says fig answered 400 | `fig` is not in `FIG_ALLOWED_HOSTS` |
| `fig-mcp` restarts, and its log says `set ...` | The named setting is empty in `fig.env` |
| 403 from the service after signing in | `FIG_MCP_AUDIENCE` is not the tag of the second application, or the team domain is wrong |
| 421 from the service | `FIG_MCP_HOST` is not the host name of the route |
| 502 from Cloudflare | The tunnel cannot reach the service URL |
| Every tool says that no profile has your email | Step 2, with the exact address you signed in with |
| Claude says it cannot connect or authorize | Managed OAuth is off, the redirect address is missing, or a Cloudflare bot or firewall rule blocks Anthropic. It connects from [these addresses](https://platform.claude.com/docs/en/api/ip-addresses) |

Some people report that claude.ai fails to authorize against Managed OAuth while
other MCP clients succeed
([anthropics/claude-ai-mcp issue 410](https://github.com/anthropics/claude-ai-mcp/issues/410)).
The cause is not confirmed. If the steps above are right and it still fails, look
there.

The service's settings are listed in [mcp/README.md](../mcp/README.md).

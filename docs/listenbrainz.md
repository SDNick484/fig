# ListenBrainz

fig can send what a listener plays to their account on
[ListenBrainz](https://listenbrainz.org). It is off until that listener gives fig their
own user token, which ListenBrainz shows in the account's settings. Each profile has its
own account, or none.

## What is sent, and when

A play is sent when it counts as one: after half of the song or four minutes, whichever
comes first, and at least 31 seconds. A shorter song counts at its end. Skips, scores,
ratings, and the song playing right now are not sent.

| Sent | Not sent |
|---|---|
| Title, artist, album, and length | The listener's name in fig |
| MusicBrainz IDs from the tags | The device, and its address |
| When the song started | File names and folders |
| That fig sent it, and its version | Everything else |

- **From connecting on.** Plays from before are sent only if the listener asks for them.
  That includes plays made while disconnected, plays that still waited when the account
  was disconnected, and the plays of the second in which it was connected.
- **Without a title or an artist,** a play cannot be sent. It does not count as waiting.
- **Old plays have no start time.** Until fig recorded it, only the time a play counted
  was stored. The start is then that time less the listening time that a play of that
  length needs. Pauses are not known, so it can be too late.
- **The server sends,** so the device may be asleep. It sends up to 500 plays in a
  request, and at most one request in a second.

## Nothing twice

fig records which plays an account has, by the account's name and for each profile. The
record is kept after disconnecting. So a return to the same account sends nothing again,
and another account starts with nothing sent. An account that was renamed on ListenBrainz
counts as another one.

A play is recorded only after ListenBrainz says that it has it. If the connection breaks
before the answer, fig cannot know, and sends the play again with the same start time.
**Their documentation does not say what happens to a listen that arrives twice.**

## When it does not work

| What happened | What fig does |
|---|---|
| No answer, or an error on their side | Tries again after 1, 5, 30, and 120 minutes, and then once a day |
| Too many requests | Waits as long as they say |
| The token is refused | Stops until there is a new one. A new token of the same account goes on with the plays that wait |
| They refuse some plays | Finds the plays at fault by halving the request, leaves those out for good, and sends the rest |
| A play is over their limit of 10,240 bytes | Leaves it out for good |
| `FIG_PROVIDERS_ENABLED` is `false` | Sends nothing. The plays wait until it is on again |

One listener's trouble does not delay another's.

## The token

- The server needs the token to send, so it is stored as it is in `/data/fig.db`. No
  request returns it, and no log line or error message holds it.
- **Backups hold it too**, and so does `fig.db.bak`. Keep them private.
- Disconnecting deletes the token from the database, but not from older backups. If one
  got into the wrong hands, get a new token on ListenBrainz.
- Profiles are not a security boundary. Someone at home can open another profile and
  connect or disconnect its account, but cannot read its token.
- Plays that were sent stay on ListenBrainz after disconnecting, and after the profile is
  deleted in fig.

## Similar artists

This is apart from the accounts above, and needs none. **Use similar artists from
ListenBrainz**, in Settings under Library, lets **Add similar songs** and **Keep playing
similar songs** also use which artists the same people listen to. It is off at first and
holds for the whole house.

While it is on, the server looks up the artists of the songs a list starts from, and no
others:

| To | Sent |
|---|---|
| ListenBrainz | The artist's MusicBrainz ID |
| MusicBrainz, only when the tags have no ID | The artist's name, with titles of up to five of their albums in the library |

Nothing is sent about who listens, and no plays, ratings, or playlists. Both see the
server's address and that the request comes from fig. The answers come from ListenBrainz's
experimental service, are kept for 90 days (7 days when nothing was found), and are not
used while the switch is off. With `FIG_PROVIDERS_ENABLED` at `false`, nothing is asked,
and the switch is disabled.

The API is `GET /api/similar/settings`, and `PUT` with `{"similarArtists": true}`. Both
answer `similarArtists` and `disabled`.

## API

Every request names the profile in `X-Fig-Profile`, and every answer is the account:
`status` (`none`, `on`, `refused`, or `disabled`), `userName`, `waiting`, `pastPlays`,
`lastSentAt`, and `problem`, which is a sentence to show or null.

| Request | What it does |
|---|---|
| `GET /api/listenbrainz` | Reads the account |
| `PUT /api/listenbrainz` with `{"token": "..."}` | Checks the token and connects. 400 `bad_token` or 503 `unavailable` leave the earlier account as it was |
| `POST /api/listenbrainz/past` | Asks for the past plays too |
| `DELETE /api/listenbrainz` | Disconnects |

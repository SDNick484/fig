# Internet radio

The **Radio** tab holds one list of stations for the house. Add one by the address of its
stream, or of a `.pls` or `.m3u` file, or search a public directory for it.

**Few real stations have been tried.** One MP3 station from the directory played, on an Android
phone. The tests use made-up stations, so nothing here says that a certain station plays.

## What leaves the house

Radio reaches two kinds of services. With `FIG_PROVIDERS_ENABLED` at `false`, there is no
Radio tab, neither service is asked, and the server refuses the other radio requests.

| To | When | What is sent |
|---|---|---|
| A station | It is added, or played | The house's address, as with any radio app, and that the request comes from fig. Nothing about who listens |
| [Radio Browser](https://api.radio-browser.info), a free public directory | A search is sent | The words searched for |
| Radio Browser | A station of a search is added | The id of that station |

Radio Browser also sees the house's address and that the request comes from fig. fig fetches its
list of servers, at most once a day in normal use, before the first search. What is played is
never reported to it: fig uses neither its route that counts plays nor the one for votes, and
a station that was added is played without asking the directory.

Nothing is sent while someone types. A search goes when the form is sent. fig's own logs hold
neither the words nor a station's address. A proxy in front of fig, such as a tunnel, has logs of
its own, and may hold the words.

The address that the directory gives for a station is tried like one that was typed, with the
same checks, and is kept on the server only.

## What it uses

At 128 kbps, an hour of radio is about 58 MB. The server takes that from the station, once for
all who listen to it, and sends it to each listener. For a listener away from home, both go over
the house's own line, so it is twice that there. At another bit rate, it is in proportion.

A station in Ogg or Opus is converted by ffmpeg, which takes some of the server's processor.
While the music is gone, fig may play silence in the browser, which uses some battery.

## Limits

- At most **4 stations play at a time**, however many listen to each. A list holds 200.
- **HLS stations** (`.m3u8`) do not work.
- A station whose address leads into the house, or to any other private address, is refused.
- Radio that nobody has touched for 12 hours pauses.

## When the connection breaks

fig joins again by itself, and goes on where the sound broke off, as long as the server still has
that moment: it keeps the last two minutes of a station. It stops trying after 10 minutes.

A break of up to about a minute can go unheard, from what the browser holds, but only once it has
built up a reserve. A station that was just started, and that nobody else listens to, has little
in reserve: the first break is heard, and after it the radio is that much behind the live
program, with as much in reserve.

With the screen locked:

- **Android:** radio came back by itself while locked, [on one phone](radio-lab.md), after 20 seconds
  without a network. Soon after the start that was heard. A second break was not. Longer breaks
  were tried only with a trial page.
- **iPhone and iPad:** radio may stop after a longer break, and you may have to unlock the device
  for it to go on. The lock screen buttons can also go away once a paused screen goes dark. No
  iPad was tried.

## A proxy in front of fig

The stream has no end, so a proxy must not buffer it: it would hold the sound back. In nginx, set
`proxy_buffering off;` for `/api/radio/`. Radio through a Cloudflare Tunnel or Tailscale has not
been tried.

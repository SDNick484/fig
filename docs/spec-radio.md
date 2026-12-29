# fig internet radio design

Status: approved on 2026-12-25, with the decisions in section 10. Changed on 2026-12-29 after
the trials on an iPhone and an Android phone (see [the radio lab](radio-lab.md)): section 4 says
how a break is bridged. The tasks are in [the plan](plans/fig-radio.md).
Builds on: [the v1 design](spec.md), [phase 2](spec-phase-2.md), and
[phase 3](spec-phase-3.md). Their sections still hold unless this document says otherwise.

## 1. Intent

Someone wants the radio on, on the same iPad that plays the house's music, without
another app and its ads. They pick a station, it plays, and the song's name shows when the
station sends it.

Success looks like this:

- A station plays within about three seconds of a tap, at home and away.
- It goes on with the screen locked. After a loss of Wi-Fi it comes back by itself, on Android
  also while locked. An iPhone or an iPad may have to be unlocked first.
- "What was that song?" has an answer for the last few songs.
- Going back to one's own music is one tap, and the playlist is as it was.

### Not in the first version

- Recording, going back in time, and podcasts.
- Stations that send HLS only (section 7), and stations that need a login.
- Stations inside a playlist, next to songs (section 3).
- Station logos. Each would be one more file from an address nobody has checked.
- An alarm clock.

### Anti-goals

- The server becomes a way to reach other devices in the house, or a proxy for anything.
- A radio left on in an empty room uses the connection for days.
- Radio makes anything in the player for songs less reliable.

## 2. What the listener sees

A **Radio** tab in the left pane, next to Collection and Playlists.

```text
| Collection | Playlists | Radio |
| [ Search the station directory ]          [ Add address ] |
|  > Example Jazz         MP3, 128 kbps          (playing)  |
|    Sample Classical     AAC, 96 kbps               [...]  |
|    Test FM              MP3, 192 kbps              [...]  |
```

- A tap plays a station. The menu of a station has **Rename**, **Move up**, **Move down**,
  and **Remove**, with Undo.
- **Add address** takes the address of a stream, or of a `.pls` or `.m3u` file. fig tries
  it first, and says in a sentence what is wrong if it does not play.
- **Search the station directory** looks in Radio Browser, a free public directory, by
  name, and adds a station with one tap.
- The player bar shows the station, the song's name if the station sends it, and **Live**
  in place of the seek bar. Pause stops it, and Play joins the live program again. Previous
  and Next go through the stations.
- A tap on the song's name shows the last 20 names with their times. They are kept on that
  device, until it moves to another station.
- Playing any song, or Play in the playlist, ends the radio. The playlist, its position, and
  its undo steps are not touched by it.
- The sleep timer stops the radio at once when the time is up, as there is no end of a song
  to wait for.

The list of stations is **one for the whole house**, like the library. What someone listens
to is not stored: radio adds no plays, ratings, or scores, and sends nothing to ListenBrainz.

## 3. Approaches considered

**Where a station lives**

1. **Beside the playlist (chosen).** Radio is another thing the player can play. A playlist
   stays a list of songs, and saving, sorting, similar songs, statistics, and gapless playback
   stay as they are.
2. As a row in the playlist, as Amarok does. It feels more like Amarok, but a row has a
   track in the library behind it in every part of fig, and a station never ends, so most
   parts would need a special case.

**How the sound gets to the browser**

1. **Through the server (chosen).** It works away from home, where the page is HTTPS and a
   browser refuses the plain HTTP that many stations use. It can read the song's name, which
   a browser cannot. And the page goes on loading only from its own server, as the content
   security policy demands.
2. Straight from the station. No load on the server, but no names, no plain HTTP stations
   away from home, and a wider policy for every page.

## 4. The stream

`GET /api/radio/stations/{id}/stream`

- fig asks the station with `Icy-MetaData: 1`, takes the names out of the stream, and passes
  the sound on as it is. MP3 and AAC play in every browser fig supports. Others, such as Ogg
  and Opus, are converted to AAC by ffmpeg, which reads from a pipe and never from the network.
- One connection to a station serves all who listen to it. It is closed 30 seconds after the
  last one leaves.
- At most **4 stations at a time**. fig keeps the last 120 seconds of each, and at most 6 MB,
  which keeps the server inside its 512 MB. A listener further behind than that is dropped, and
  the browser joins again.
- The browser gets the names from `GET /api/radio/stations/{id}/now`, every 10 seconds while
  it plays.
- After a break the browser tries again, with the waits that songs use today, and goes on where
  it broke off (below).
- A radio that has played for 12 hours without a touch stops, and says so. Play goes on.

At 128 kbps, an hour is about 58 MB, down to the house and, away from home, up again.

### When the connection breaks

The trials showed three things. A phone that is locked and silent for a while loses its right to
play, and it seems its network too, and radio then stays gone until someone unlocks it. A phone
needed 5 to 18 seconds from turning Wi-Fi on again until sound arrived. And Chrome asks by itself
for the rest of a stream that broke off, and drops what it gets if that begins somewhere else.

So radio does three things:

1. **It holds sound in reserve.** Who joins gets what fig has kept, up to 60 seconds, at once. A
   short break is then not heard.
2. **It goes on where it broke off.** A browser that asks for the rest of its stream, or joins
   again and says how far it had played, gets the sound from that moment on, if it is among the
   last 120 seconds. Otherwise it gets the live program.
3. **It plays silence during a break**, where the browser can play two things at once. The phone
   then sees an app that plays, and lets it go on. It uses some battery, only while the music is
   gone, and it ends after 10 minutes, when songs give up too.

**What this cannot do.** A station that nobody listened to has nothing kept, and sends only a few
seconds ahead when fig joins it. Until the first break, the reserve is as long as that. The first
break is therefore heard, and after it the listener is that much behind the live program, with as
much in reserve. Waiting a minute before the first sound, or playing a little too slowly to
gather a reserve, would both be worse.

The iPhone and the Android phone took the simple answer, a stream without a length and with status
200, so no length has to be made up. No iPad has been tried yet.

## 5. Safety

People type addresses here, and the server fetches them. Without care, that would let anyone
who can open fig reach the router or the NAS through it.

- fig fetches only from a **stored station**. No route takes an address and returns what is
  there. A failed try to add one says "does not answer", "is not a stream", or "is not allowed",
  and never shows what it found.
- Only `http` and `https`, without a user name or password in the address.
- Every address is resolved and checked, and fig connects to the address it has checked, as it
  does for cover and wiki lookups today (`PublicOnlyTransport` in `src/fig/providers/http.py`).
  That code is for HTTPS only and has to learn plain HTTP. **Private addresses are always
  refused**, so a radio server inside the house cannot be added. Each redirect is checked again,
  up to three.
- Answers are read within limits: 64 KB for a playlist file, 16 KB for headers, a name of at
  most 255 characters, and 10 seconds to begin.
- The answer must be a kind of sound that fig knows. fig sets the type it sends on by itself,
  with `nosniff`, so a station cannot serve a page or a script from fig's own address.
- ffmpeg gets a list of the formats it may read, and only the pipe.
- Names from stations and the directory are shown as text.
- With `FIG_PROVIDERS_ENABLED` at `false`, there is no Radio tab, and the routes answer 403.

## 6. What leaves the house

| To | Sent |
|---|---|
| A station | The house's address, as with any radio app, and that the request comes from fig. Nothing about who listens |
| Radio Browser, only on a search | The words searched for. Not which station is played, though the directory asks apps for that, to rank stations |

The stations and the directory are the only new contacts. Neither is used before someone opens
the search or plays a station.

## 7. What is hard, and what happens then

| Case | What fig does |
|---|---|
| The station sends HLS (`.m3u8`) | Says that this kind of station does not work yet. Search leaves them out where the directory marks them |
| It sends no names | Shows only the station |
| The names are in an old encoding | Reads UTF-8, else Windows-1252 |
| Two devices play the same station | One connection to it, and the devices may be up to two minutes apart |
| The station itself breaks off | fig joins it again. Listeners keep their connection, and hear what is left in reserve |
| Four other stations are playing | Says so, and names the limit |
| A phone call interrupts it | Stops, and Play joins the live program |
| The directory does not answer | Adding by address still works |

## 8. Data

One table, `radio_stations`: id, name, address, kind of sound, bit rate, position, and when it
was added. At most 200 stations. It is part of the normal backup.

## 9. How it is built

The trial page came first. The rest is seven tasks in [the plan](plans/fig-radio.md): the safe
fetcher, the stations, the stream, the player, the tab and the player bar, the directory, and the
smoke test. The fetcher gets a security review of its own before it is merged.

## 10. Decided

1. **One list of stations for the house**, not one for each listener. A station is like an
   album: part of what the house has.
2. **Stations stay out of playlists.** It is what keeps this small.
3. **The Radio Browser search is wanted**, next to adding by address. The words searched for
   leave the house, and nothing else does (section 6).

## Sources

- Radio Browser: [the API](https://api.radio-browser.info), which asks apps to look up its
  list of servers first and to say who they are.
- Android and sound in the background: [the rule in Android
  17](https://developer.android.com/about/versions/17/changes/bg-audio).
- iPads and partial answers: [an FFmpeg user's report](https://ffmpeg.org/pipermail/ffmpeg-user/2021-January/051348.html)
  and [an Icecast patch from 2008](https://lists.xiph.org/pipermail/icecast/2008-August/011286.html).
  Neither is recent or official, which is why the trial came first.

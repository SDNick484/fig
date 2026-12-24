# fig phase 3 design: similar songs

Status: draft, 2026-12-24, waiting for the owner's approval
Builds on: [the v1 design](spec.md) and [the phase 2 design](spec-phase-2.md). Their
sections still hold unless this document says otherwise.

## 1. Intent

Someone has a playlist that is just right, and wants more of it from the music that is
already in the house. fig looks at the playlist, and finds songs in the library that
belong with it.

Success looks like this:

- Ten songs for a car ride become forty, and only a few have to be thrown out.
- A short playlist that is played in the evening goes on by itself in the same spirit.
- It brings back songs the listener has but forgot.
- When a pick is odd, fig can say why it was picked.

### Not in this phase

- Songs that are not in the library, and links to buy or stream them.
- Mixes that fig makes by itself, such as one for each day.
- Starting from one song or one artist. A playlist with one song does that.
- Analysis of the sound beyond the moodbar, and any trained model.

### Anti-goals

- Listening history, playlists, or a listener's name leaves the house for this.
- One listener's plays or ratings change, or show in, another listener's picks.
- The list wanders: after two hours it plays something that has nothing to do with the
  songs it started from.
- The server leaves its 512 MB, or a song change waits for a pick.

## 2. What the listener sees

The playlist's menu gets two entries. Both need at least one song in the list.

- **Add similar songs** adds 15 songs to the end, once. They are selected, so one tap
  removes them all, and it is one undo step. Choosing it again adds other songs.
- **Keep playing similar songs** makes the list endless, as in phase 2 section 2: up to 5
  played songs, the one that plays, and 15 upcoming, with **Refill**, **Stop adding**, and
  **Go back**. The header says `Similar to <name of the playlist>, endless`.

```text
| Similar to Road trip, endless            [Refill]  [Stop adding] |
|    4  Song four      Band one     (played, dimmed)               |
| >  5  Song five      Band two     (playing)                      |
|    6  Song six       Band three                          [ ... ] |
|                        Why this song?                            |
|                        Listeners of Band one also play           |
|                        Band three. From the same years.          |
```

- The menu of a song that fig picked has **Why this song?**, with at most two reasons in
  words.
- When nothing more fits, fig says so and adds fewer, or none. It does not fill up with
  songs that do not belong.
- Settings, for the whole house: **Use similar artists from ListenBrainz**, off at first.
  Its text says what is sent (section 4). While it is off, the two entries work, and a line
  under the picks says that turning it on makes them better.

## 3. How songs are picked

The songs in the playlist are the **starting songs**. Every other song in the library
gets points for how well it goes with them:

| Signal | How it counts |
|---|---|
| Similar artists | The song's artist is one that listeners of a starting artist also play. The strongest signal, when it is on |
| Same artist | Counts, but section 3.1 keeps one artist from taking over |
| Genre | A genre they share. A rare one says much, and one that a third of the library has says almost nothing |
| Years | Near the years of the starting songs, by original year |
| Playlists | The song is in a saved playlist of this listener together with starting songs |
| Same sitting | This listener has played it within half an hour of starting songs, more than once |
| Moodbar | Its colors are like theirs. Only enough to choose between songs that are otherwise equal |
| Taste | This listener's rating and score. No rating is neutral, not bad |

A signal that is missing, such as a song without a year, counts as neutral. Points are
added up per starting song, and the best few matches count, so a playlist with two moods
gets songs for both, and not songs halfway between them.

### 3.1 Rules

- Never picked: a song that is in the list, one that this listener rated one star or
  less, and one whose file is missing. The same song on a second album counts as the same
  song.
- At most 2 songs by one artist in 15, unless the starting songs are all by one or two
  artists, and never two in a row.
- Picks are drawn at random from the best ones, and better ones are drawn more often. So
  asking again gives something new.
- A song played in the last day is held back, and a good song not heard in a long time
  gets a little extra.
- An endless list always compares with the starting songs, never with its own picks. That
  is what keeps it from wandering. A song that the listener adds by hand becomes a starting
  song.
- Skipping a pick lowers its artist for the rest of that list, and nothing else.
- Everything of phase 2 section 2.2 holds: the last 1,000 songs are not repeated, a top-up
  is no undo step, and playing never waits for the server.

### 3.2 What a trial showed

These signals were tried on a real library of several thousand songs with ordinary tags.
For a song, the ten best matches from other albums were taken, and it was counted how
often they were by the same artist. It is a rough measure, but it needs no opinion.

| Signal | Against picking at random |
|---|---|
| Moodbar alone | about 5 times as often |
| Genre and years | about 14 times as often |
| Genre, years, and moodbar | about 17 times as often |

- So the moodbar does say something about the sound, but little. It does not tell
  genres apart.
- The genres in the tags were broad: three of them covered most of the library. Genre and
  years find songs that do not clash, and not songs that belong together.
- For one well-known band, more than half of the 100 artists that ListenBrainz calls
  similar were in the library, with hundreds of songs. Nothing in the files says as much.
- Playlists and sittings are the best local signals, and are empty in a new install. They
  grow by themselves.

## 4. Similar artists from ListenBrainz

ListenBrainz publishes which artists the same people listen to, for anyone and without
an account.

- For each starting artist, fig finds its MusicBrainz ID: from the tags, or else by
  asking MusicBrainz for the name. An uncertain match is not used. Then it asks
  ListenBrainz for the artists similar to it.
- **What is sent:** the artist's name or ID, and nothing about the listener, the playlist,
  or the plays. v1 sends the same kind of request to find a cover.
- Only artists of starting songs are looked up, never the whole library. Answers are kept
  for 90 days, and an artist without an answer for 7.
- Lookups follow the limits that hold for both services now, one request per second each.
  So the first time for a playlist with many artists takes a while. fig picks with what it
  has, and does not wait: later picks are better.
- With providers turned off, nothing is asked, and the setting says why.
- If the service is gone one day, the feature still works, as with the switch off.

This has nothing to do with a listener's own ListenBrainz account (phase 2 section 5), and
needs none.

## 5. Approaches

1. **Points from tags, history, and similar artists, worked out when asked (chosen).** It
   can say why, it adapts at once to a new song or rating, and it needs no new dependency.
2. **Similar artists only.** The strongest signal by itself, and no help for unknown artists,
   without the internet, or with the switch off.
3. **A model that listens to the files.** It would know the sound itself. It needs a
   large dependency and hours of work on a small home server, and it cannot say why. The
   points above leave room for it as one more signal.
4. **ListenBrainz's own recommendations.** They need each listener's history there, and
   mostly name songs that are not in the library.

## 6. Quality

v1's section 11 holds. In addition:

- Picking is a function of its inputs and a seed for the dice, and is tested as one: the
  rules of 3.1, a missing signal, a library with one artist, and an empty answer.
- A run of 200 top-ups with made-up songs of two kinds stays with the kind it started
  from.
- Two listeners: the plays, ratings, and playlists of one never change the picks of the
  other.
- 15 picks from 15,000 songs, with 100 starting songs, take under 300 ms on the slowest
  supported server.
- The lookup is tested with recorded answers, a refusal, a slow answer, and a wrong
  shape. No test uses the network.
- A script repeats the trial of 3.2 on the owner's library, to set the weights by
  measurement. Its numbers stay out of the repository.
- The browser smoke test adds similar songs, reads a reason, and plays an endless list
  through a few song changes.

## 7. Needs the owner

- Approval of this design, and of the switch being off at first.
- Before release: an evening with three real playlists, noting which picks were wrong.

## 8. Left to the builder

The weights, the exact ListenBrainz address (the documented one is preferred to the
experimental one), module layout, API shapes, table and column types, how sittings are
found quickly, and the wording of messages.

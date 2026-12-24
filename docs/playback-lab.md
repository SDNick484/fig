# Playback lab

The page at `/lab/playback` shows what an iPad or iPhone does with audio while
its screen is locked (spec 7.3 and 7.4). It plays generated test tones, so it
needs no library and no profile. It works over plain HTTP. The server makes the
tones with ffmpeg the first time the page asks, in `cache/lab/` in the data
folder.

## Start the server

On a computer on the same network as the iPad and iPhone, either with Docker:

```sh
docker build -t fig .
docker run --rm -p 8080:8080 -e FIG_ALLOWED_HOSTS=music.example.com fig
```

Or from a checkout, after `make setup`:

```sh
(cd web && npm run build)
FIG_DATA_DIR=data FIG_ALLOWED_HOSTS=music.example.com \
  .venv/bin/python -m uvicorn --factory fig.app:create_app_from_env --host 0.0.0.0 --port 8080
```

Replace `music.example.com` with the name or address you will type on the
device. Stop the server when you are done.

## On the iPad, then on the iPhone

1. Open `http://music.example.com:8080/lab/playback` in Safari.
2. Turn the volume up. Disconnect Bluetooth speakers and headphones, or note
   that you used them.
3. Tap a case, read its steps, and follow them. Do cases 1 to 5 in order, then
   the extras if you have time.
4. To lock, press the top button (iPad) or the side button (iPhone). "Lock right
   away" matters: a change that happens with the screen on tests nothing, and the
   result says so.
5. After each case, tap what you heard. The page cannot hear.
6. At the end, tap **Copy results** and paste them into issue #37. If nothing
   pastes, touch and hold the selected text in the box and choose Copy. If the
   issue refuses the text as too long, paste it in two comments.
7. Do not reload the page while airplane mode is on. A page that was closed or
   reloaded keeps its log.

## What each case decides

| Case | What happens | What it decides |
|---|---|---|
| 1 | One player. Its source changes to the next tone on the network when a tone ends | Whether changing the source while locked works at all. This is the fallback in Task 24 |
| 2 | One player. The next tone is downloaded while the current one plays, and played from memory | Whether Task 24 plays a preloaded track while locked. **If it fails, Task 24 (#24) needs a follow-up**: the engine streams, and the limit is documented |
| 3 | All tones are downloaded, then the network is turned off | Whether a held track survives losing the network at the change |
| 4 | Two players take turns. The second is loaded in the tap on Start | Whether Task 37 (#37) can use two players on iOS |
| 5 | Pause, play, next, previous, and seek on the lock screen | Which Media Session actions the lock screen offers and delivers |
| Extra: case 1 offline | Case 1 with the network turned off. Silence after the first tone is expected | A comparison for case 3, to show that the network really was off |
| Extra: gap, one or two players | One 20 second tone in two files, with nothing to hear at the join if the player is perfect | How long the gap sounds, for Task 37 |

In a result, the gap is the time from the end of one tone to the `playing` event
of the next. "s late" means that the change came later by the clock than the
length of the tone allows, which happens when the page is asleep while locked.

## Results

Fill in one row for each device: "yes", "no", or a few words. For the gaps, write
the milliseconds from the page and what you heard.

| Device and iOS version | Case 1 | Case 2 | Case 3 | Case 4 | Case 5 buttons | Gap, one player | Gap, two players |
|---|---|---|---|---|---|---|---|
| iPad | | | | | | | |
| iPhone | | | | | | | |
| iPad, home screen app (optional) | | | | | | | |
| iPhone, home screen app (optional) | | | | | | | |

### Measured on a computer

The gap in the sound itself, recorded in Chromium on Linux from the player's real
engine, with four tones of 3 seconds in a row, on 2026-12-24. Below zero, the two
tones overlap.

| File | One element | Two elements |
|---|---|---|
| FLAC | 8 ms | -3 to 0 ms |
| AAC | 8 ms | -3 to 0 ms |
| MP3 | 8 ms | -3 ms, and 10 ms after a first track that is not in memory |

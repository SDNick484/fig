# Radio lab

The page at `/lab/radio` shows what an iPad or iPhone does with a live stream, also
while its screen is locked. Internet radio is built on the answers (task 1 of
[the design](spec-radio.md)). The stream comes from fig itself, so the page needs no
station, no library, and no profile. The server makes the sound with ffmpeg the first
time the page asks, in `cache/lab/` in the data folder.

## Start the server

The same as for the [playback lab](playback-lab.md#start-the-server).

## On the iPad, then on the iPhone

It takes about 20 minutes for each device.

1. Open `http://music.example.com:8080/lab/radio` in Safari, with the name or address of
   your server.
2. Turn the volume up. Disconnect Bluetooth speakers and headphones, or note that you
   used them.
3. Do cases 1 to 5 in order, then the extra one if you have time. Tap a case, read its
   steps, and follow them. Case 1 also picks the stream that the others use.
4. To lock, press the top button (iPad) or the side button (iPhone).
5. After each case, tap what you heard. The page cannot hear.
6. At the end, tap **Copy results** and paste them into issue #144. If nothing pastes,
   touch and hold the selected text in the box and choose Copy.

The results name the browser and what it asked the server for. They hold no address and
no name.

## What each case decides

| Case | What happens | What it decides |
|---|---|---|
| 1 | Four streams, one after the other: MP3 and AAC, each without a length and with a made-up one | How fig answers when a device asks for the first two bytes, and whether AAC can be the format for stations that have to be converted |
| 2 | Five minutes with the screen locked, and a song name that changes every 10 seconds | Whether radio goes on while locked, and whether the page can still ask for the song's name then |
| 3 | Pause, play, next, and previous on the lock screen | Whether Play can join the live program again from the lock screen, also after two minutes |
| 4 | The server ends the stream every 45 seconds | Whether the page can join again by itself while locked. If not, the server has to hide every break from the device |
| 5 | Airplane mode on, and off again | Whether radio comes back after a loss of Wi-Fi while locked, or only once someone unlocks |
| Extra | Case 2 with the other kind of answer | Whether the kind of answer matters while locked |

In a result, "back after" is the time from the last sound to the next. "The slowest timer"
is how long the page slept at most while the screen was locked: it asks to be woken every
second.

## Results

Fill in one row for each device: "yes", "no", or a few words.

| Device and iOS version | Case 1: streams that played | Case 2: five minutes, name changed | Case 3: buttons | Case 4: came back | Case 5: came back |
|---|---|---|---|---|---|
| iPad | | | | | |
| iPhone, in Safari (2026-12-27, iOS version not noted) | All four. AAC with a made-up length took 10 seconds to begin | Five minutes on one connection. The name was not noted | Pause worked. The buttons were gone once the screen went dark, so Play could not be tried | Yes, while locked | Only after unlocking |
| iPad, home screen app (optional) | | | | | |
| Android phone, in Chrome (2026-12-28, versions not noted) | Three. AAC with a made-up length failed | Five minutes on one connection. The name was not noted | The buttons stayed after a pause, also with the screen dark. Next, previous, and the two-minute pause were not seen by the server | Not tried | Only after unlocking, in a second run too |

### What the iPhone showed

- The simple answer, without a length, is enough for MP3 and for AAC.
- The buttons go away after a pause with an ordinary song in fig 0.4.1 too, so this is not about
  live streams.
- WebKit's source fits both failures: 10 seconds after a page's sound ends, it no longer keeps the
  page awake (`audibleActivityClearDelay` in `WebPageProxy.cpp`, read on 2026-12-27). Asleep, a
  locked page cannot join again. That the buttons go for the same reason is likely, and not proven.
- Not tried: playing silence during a pause or a break. To WebKit that is a page that plays, so it
  may stay awake. It would have to begin within those 10 seconds, and it costs some battery.

### What the Android phone showed

- The simple answer, without a length, is enough for MP3 and for AAC here too.
- A pause is safe: the buttons stay on the lock screen.
- A loss of Wi-Fi is not. In the second run the server saw no request until the phone was unlocked,
  so the page did not ask, or its requests did not get out. Which of the two is not known: the
  page's own log was not copied.
- One explanation that fits: Chrome for Android may freeze a hidden page once it has been silent for
  a while (`kStopInBackground` in `features.cc` and `page_scheduler_impl.cc`, read on 2026-12-28),
  and Android may freeze an app that no longer plays. Not proven.
- After a break, Chrome first asks for the rest of the stream by itself, with a range.
- Not tried, and useful on both systems: silence that plays during a break, and a longer reserve of
  sound in the browser, so that a short break is never heard.

### Tried on a computer

Chrome 159 on Linux, on 2026-12-25, with the screen on. Three of the four streams played.
AAC with a made-up length began and then failed: Chrome asked for the last bytes of the
made-up file. After the server was stopped and started again, the sound came back by itself.

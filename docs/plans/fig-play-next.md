# Play next

Status: approved, 2027-01-01
Builds on: [the v1 design](../spec.md), sections 4.3 and 7.5.

## Intent

While a playlist is shuffled, pick a song, hear it right after the current one, and then
go on shuffling. Queue nearly does this, but it joins the end of the queue, and its name
does not say that it goes before the shuffled order.

## Behavior

- **Play next** is above Queue wherever Queue is: the collection, the music tab, the
  playlists tab, a playlist row, and the toolbar for selected rows.
- The songs go to the front of the queue, in their own order. The latest Play next wins.
- Songs from outside the playlist get rows right below the current one. A row that is in
  the playlist stays where it is, and one that is already queued moves to the front.
- It holds for every shuffle and repeat mode, and for an endless playlist. Stop after
  this track still stops.
- Adding from outside the playlist says `Playing next: 1 track`.
- Queue, Append, and the plus button stay as they are.

## Approaches

- **The front of the queue (chosen).** The queue already goes before the play order in
  every mode, is saved, and has a marker in the row.
- **Only a new place in the play order.** Songs that are queued would still play first,
  and nothing in the list would show what comes next.
- **Rename Queue.** It would still join the end of the queue.

## A song must not play twice in a row

A queued row does not move the place in the play order. A row that was added right after
the place would play from the queue, and then again from the order. So when a queued row
starts that the order would have played next anyway, the order goes on from it. In repeat
album, a song from another album is not next in the order, so the album still repeats.

## Tasks

- [x] `working.ts`: the action `{ type: 'queueNext', keys }`, and `setCurrent` as above.
  Tests in `working.test.ts`, `order.test.ts`, and both random walks.
- [x] `commands.ts` and `createPlayer.ts`: `playNext(ids: number[]): void`, one undo step.
  Tests in `createPlayer.test.ts`.
- [x] The menus, the toolbar, and the messages. Tests beside each of them.
- [x] `spec.md`, `README.md`, and `CHANGELOG.md`. `make -j check`, and a look in a browser.

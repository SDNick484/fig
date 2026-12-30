# Internet radio: what leaves the house

Radio reaches two kinds of services. With `FIG_PROVIDERS_ENABLED` at `false`, there is no
Radio tab, and neither is asked.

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

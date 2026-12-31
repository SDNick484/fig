# fig on the home screen

fig can be added to the home screen of a phone or a tablet, with its own icon and
name. It can then open like an app, without the browser's bars. Whether it does
depends on the device and on the address.

## iPad

1. Open fig in Safari.
2. Tap the Share button, then **View More**, then **Add to Home Screen**.
3. Turn on **Open as Web App**.
4. Tap **Add**.

These are [Apple's steps for iPad](https://support.apple.com/guide/ipad/open-as-web-app-ipad8f1f7a29/ipados).

## iPhone

1. Open fig in Safari.
2. Open the Share menu. Depending on the layout of Safari's tabs, the Share button
   is in the toolbar, or behind the button with three dots.
3. Tap **Add to Home Screen**. If it is not in the list, add it with
   **Edit Actions**, at the bottom of the list.
4. Turn on **Open as Web App**, then tap **Add**.

These are [Apple's steps for iPhone](https://support.apple.com/guide/iphone/open-as-web-app-iphea86e5236/ios).

## Android, with Chrome

With an `https://` address, such as the one for use
[away from home](remote-access.md):

1. Open fig in Chrome.
2. Tap your profile, then **Settings**, then **Install**. The button is there once Chrome
   offers it, which can take half a minute of use.

Or, from Chrome's own menu: tap the three dots, then **Install and create shortcut**, then **Install**
   ([Chrome's help](https://support.google.com/chrome/answer/9658361?co=GENIE.Platform%3DAndroid)).

With an `http://` address, as at home, Chrome does not install a web app:
installing [requires HTTPS](https://web.dev/articles/install-criteria). You can
still add a shortcut:

1. Open fig in Chrome.
2. Tap the three dots, then **Install and create shortcut**, then
   **Create shortcut**, then **Add**.

[Chrome's help](https://support.google.com/chrome/answer/15085120?co=GENIE.Platform%3DAndroid)
says that a shortcut with the Chrome logo opens in Chrome, so expect the browser's
bars.

## A computer, with Chrome or Edge

The same button in fig's settings installs it as an app with a window of its own. This also needs
an `https://` address, or `http://localhost` on the machine that fig runs on.

## Plain HTTP on an iPad or iPhone

The rule above is Chrome's. WebKit, the engine of Safari, says
that from iOS and iPadOS 26
[any site can be added to the Home Screen and opened as a web app](https://webkit.org/blog/17333/webkit-features-in-safari-26-0/),
with no requirements for it. Neither that page nor Apple's steps mention HTTPS, in
either direction.

## What is different then

- **On an iPad or iPhone, choose your profile once more.** The app on the Home
  Screen keeps storage of its own. Safari
  [copies cookies into it when you add it, and no other local storage](https://webkit.org/blog/14787/webkit-features-in-safari-17-2/),
  and fig keeps the chosen profile, and the settings for this device, in local
  storage.
- **There is still no offline mode.** fig needs to reach its server, as in a
  browser.

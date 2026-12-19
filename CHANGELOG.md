# Changelog

## 1.0.5

- On Linux without XWayland, Ask Me tells you once why no popup opens, and you answer in the chat. The panel shows a warning too.
- If XWayland stops responding after popups have worked, Ask Me tells you again: it usually comes back on its own, and if it keeps failing, restart the computer.
- On Linux, if the away check stops working while a popup is open, the popup stays open.
- On macOS, Orca reached through a symlink is recognized, so the hooks aren't turned off by mistake.
- The popup log is written safely when several popups open at once.
- Every popup test now runs on Windows, Ubuntu and macOS.
- README: the Linux requirements and what happens without XWayland.

## 1.0.4

- README: a demo video, a TL;DR and badges.

## 1.0.0

First release.

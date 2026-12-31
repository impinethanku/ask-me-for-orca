# Changelog

## 1.1.6

- On Windows, if a popup's page fails to load before it appears, Ask Me now tries it once more before switching to the older window.
- The older window can't show visuals. It now says "Open the visual in Orca." instead of leaving an empty box.

## 1.1.5

- On Windows, the popup no longer presses the Alt key to bring itself, or Orca, to the front. That key press could reach the app you were working in and open a menu or upset what you were typing.

Good to know:

- Windows can sometimes refuse to hand the keyboard to the popup. If what you type doesn't show up in it, click the popup again.
- If Orca doesn't come forward after you choose **Answer in the app**, open it yourself. Your question is waiting there.

## 1.1.4

- In an Orca chat, what you send from a reply popup now goes in as your own message, the same as if you had typed it there. Before, it was marked as not coming from you, so Claude could ask for your approval again.
- If Ask Me can't confirm that your answer arrived, it isn't sent twice. Claude gets the path of a saved copy instead.

Good to know:

- In bot group rooms, and in terminals outside an Orca chat, a popup answer still arrives the old way.
- Claude can't tell a popup answer from one you typed in the chat.

## 1.1.3

- A visual that uses picture files from your computer now shows them in a popup. Before, you saw broken pictures, although the same visual looked right in the Orca chat.
- A visual with large pictures, or a very long one, now opens in the Windows popup too.
- Links and page refreshes inside a visual can't open a website in the popup.

Good to know:

- A visual with local pictures runs no scripts in the popup and loads nothing from the internet. Open it in Orca if you need its buttons or charts.
- If the pictures are over 8 MB in total, the popup says to open the visual in Orca.
- On Windows, clicking a web link inside a visual leaves a blocked page in its place. You can still answer.
- A picture whose path a script builds, or an SVG that picks one part with `#name`, may not look right.

## 1.1.2

- A line break an agent puts inside a table cell, written `<br>`, now breaks the line in a popup. Before, you saw the letters `<br>`. It works in the rest of a question and in option descriptions too, and stays as written inside code.
- For a question from a bot group room, **Answer in the app**, **Open Orca** and a row of the recent list now open that room. Before, they only brought Orca forward. This needs Orca 1.4.324 or newer.

Good to know:

- An option's name and a question's short header still show `<br>` as text.
- A room can't be opened if it was deleted, or if the bot that asked has left it. Orca comes forward and the panel says to open the room.
- If Orca is still loading its window, it may open the bot's own chat instead of the room.

## 1.1.1

- A dot next to **Settings** tells you when a newer version is in Orca's marketplace. What changed and **Update** are at the top of the settings.
- It asks GitHub once a day and sends nothing about you or your questions. Turn it off with **New version notice** in the settings.
- Ask Me has its own icon in the marketplace.
- Korean labels in the panel no longer break in the middle of a word when it is narrow.

## 1.1.0

- While you're in Orca, questions from other chats now pop up too, also while a terminal, file or browser tab is open. A question whose chat is on screen stays in Orca.
- A new setting, **Show other chats' questions in Orca**, is on from the start. Turn it off to get no popups while you use Orca.
- Orca is no longer in the list of apps with no popup, because the new setting covers it. The rest of your list stays as it was.
- A popup closes by itself when you open the chat that asked, unless you've started an answer.
- For an agent in a terminal, **Answer in the app** and the recent list go to that terminal. If it is closed, Ask Me says so.
- Questions from a bot group room are answered from the popup's options only. A written answer goes in the room.
- Picking a question from a list left over from before a plugin restart finds it again.
- An answer sent just as the popup closes is no longer lost in most cases.
- In the settings, language comes first, and a few labels are shorter.

Good to know:

- With more than one Orca window open, no questions pop up while you use Orca.
- For a chat in a project workspace, the button opens the workspace but may not switch to the chat's tab. Orca has no command for that yet.
- On Linux under Wayland, Ask Me may not see that Orca is in front, so popups can open while you use it.

## 1.0.6

- On macOS, a popup no longer flashes as an empty window at the top left before it moves to its place.
- If another program briefly holds a file while Ask Me starts, it tries again instead of stopping with an error.
- Settings taken from an older Ask Me copy are handed over fully even if the start is interrupted.
- On Linux, a script inside a question's visual can no longer send messages to the popup window.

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

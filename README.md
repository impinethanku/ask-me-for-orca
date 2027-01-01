# Ask Me for Orca

[한국어](README.ko.md)

<p align="center"><a href="https://github.com/impinethanku/ask-me-for-orca/releases"><img src="media/badges/release.svg" alt="release" height="28"></a> <a href="LICENSE"><img src="media/badges/license.svg" alt="license" height="28"></a> <a href="https://orca.dev/download"><img src="media/badges/orca.svg" alt="Orca version" height="28"></a> <a href="#install"><img src="media/badges/platforms.svg" alt="platforms" height="28"></a></p>

**TL;DR:** Ask Me opens a small window when an agent in Orca asks you something, even while you're in another app. Answer Claude Code in the popup, and OpenCode too after enabling its integration; for other agents, jump to the chat. Works on Windows, macOS and Linux.

<img src="media/cover.png" alt="Ask Me: an agent's question in a small window, on top of a page about folding a paper crane">

https://github.com/user-attachments/assets/9b9d6f5e-6c6a-46ea-afc4-07a5a653653c

Ever come back to Orca after browsing, only to find your agent had been waiting an hour for you to pick an option?

That's why I made Ask Me. When an agent in Orca needs an answer while you're in another app, the question opens in a small window. Answer Claude Code right there; turn on OpenCode's integration to answer OpenCode there too. For the others, one click takes you to the chat.

The popup doesn't take your keyboard, so whatever you were typing keeps going to the app you were in until you click the popup.

It works with Orca on Windows, macOS and Linux.

| Agent | What opens a popup | Where you answer |
| --- | --- | --- |
| **Claude Code** | Multiple-choice questions, and replies that end with a question | In the popup |
| **OpenCode** | Questions submitted through OpenCode's question forms. These can include questions without options. | In the popup, after enabling its integration (OpenCode 2.5 or newer) |
| **Other agents in Orca** | Questions sent through supported question tools, including questions without choices. | In the chat. **Go to the chat** takes you there. |

<img src="media/demo.gif" alt="A popup asks where exported files should go. Downloads is picked and sent. A second popup is folded into an icon, opened again and answered.">

## Claude gives you choices

<img src="media/guide.png" alt="The popup with five numbered parts: project and progress, fold or close, choices, your own words, and the two buttons">

- You get one window per chat, and the name and color at the top tell you which one is asking. Orca bots show their own name and color.
- If you miss a question, the popup points it out before sending.
- The window grows and shrinks to fit the question. It stays on top of other windows, and you can drag it by the top bar.

## Claude's reply ends with a question

<img src="media/reply.png" alt="A reply popup with four numbered parts: Claude's reply, links, your answer, and images">

- Ask Me checks the end of Claude's reply for a question, in English and Korean.
- It opens at the end of the reply, where the question is. Long replies show the last 3,000 characters.
- Tables, lists, code blocks and supported HTML visuals from Orca chats can also be shown, with the pictures in them.
- Images can be PNG, JPG, GIF, WebP or BMP. Paste them or drop them in. If one can't be saved, the popup tells you and keeps your answer.

## Other agents ask you something

The popup is only for reading: the agent's name at the top, then the question and its choices, with nothing to fill in. With the default setting, **Go to the chat** brings Orca to the front:

- The button opens the bot's chat or switches to the agent's terminal.
- For any other chat, its workspace opens.

If you chose another app in Settings, the button brings that app to the front instead.

Answer in the chat and this read-only popup closes by itself.

To answer OpenCode in the popup, turn on **Answer OpenCode in the popup** in the panel's settings and reopen OpenCode. The switch is there when OpenCode is installed.

## You're away from your computer

<img src="media/away.png" alt="A multiple-choice popup with the note: Closes after 3 min with no input">

After 2 minutes with no mouse or keyboard input, new multiple-choice popups don't open. After 3 minutes without mouse or keyboard activity, an open multiple-choice popup closes unless you've selected an option, typed a reply or attached an image. Either way the question waits in the chat.

Popups for Claude's replies don't follow these two times. They stay for 25 minutes, and so does any popup you just don't answer while you're at the computer.

All three times can be changed, and 0 turns off the first two.

On Linux under Wayland (through XWayland), Ask Me can't tell when you're away, so these two times don't apply and the popup doesn't show the closing note.

## You're too busy to answer

| | What happens to the popup | What happens to the question |
| --- | --- | --- |
| **Fold it** | Shrinks to an icon and keeps what you typed. Click the icon to open it again. | Still waiting for you |
| **Close it** (× or `Esc`) | Gone for good | Waits in the chat |
| **Answer in the chat** | Closes by itself, or stays open if you've started an answer | Answered |
| **Open that chat in Orca** | Closes by itself after a moment, or stays open if you've started an answer. On Linux under Wayland it can also stay open when you come back from another app. | Waits in the chat |
| **Run out of time** | Closes and saves what you typed | Waits in the chat |

Closing with ×, `Esc` or **Answer in the app** discards what you typed.

Several folded popups line up without covering each other.

<img src="media/panel.png" alt="The Ask Me panel in Orca with five numbered parts: recent popups, settings, preview popup, the on and off switch, and open unsent answer">

## When it stays closed

- Orca is in front with the chat that asked open, or an app on your skip list is in front. While you're in Orca, a question from another chat still pops up, also while a terminal, file or browser tab is open; turn off **Show other chats' questions in Orca** and no questions pop up while you use Orca. Also while you're in Orca, a question from a bot group room or from an agent in a terminal pops up only when that room, its thread or that terminal isn't on screen, as with a chat. A question asked while Ask Me can't tell whether it's on screen stays in Orca. With more than one Orca window open, Ask Me can't tell which chat is on screen, so no questions pop up while you use Orca. On Linux under Wayland, Ask Me may not see that Orca is in front, so popups can open while you use Orca, even with that switch off. While you use another app, a group room's question does pop up: you can answer its options in the popup, and a written question is only shown there, to answer in the room.
- The chat is in a folder you skip, or the question has a word you skip. Upper and lower case don't matter.
- You switched popups off in the panel.

Claude Code's popups keep working after you quit Orca. To stop them, use the switch in the panel or disable the plugin.

## Install

You need:

- Orca 1.4.248 or newer
- Windows: PowerShell 5.1 and Python 3.10 or newer
- macOS: Python 3.9 or newer. The `python3` that comes with Apple's Command Line Tools is enough.
- Linux: an X11 desktop, or Wayland with XWayland, Python 3.9 or newer, GTK 3 with WebKitGTK (`python3-gi`, `gir1.2-webkit2-4.1`), and `xdotool` and `xprop`. Without XWayland no popup opens: you answer in the chat, and Ask Me says why once each time the plugin starts, and again if XWayland stops responding after popups have worked.
- For Claude Code: a version that supports `args` and `asyncRewake` in [hooks](https://code.claude.com/docs/en/hooks)
- To answer OpenCode in the popup: OpenCode 2.5 or newer

1. Turn on plugins in Orca Settings → Plugins.
2. Open a terminal (PowerShell on Windows, Terminal on macOS or Linux). Run the command below, then review the installation prompt and enable Ask Me in Orca.

   ```sh
   orca plugin install impinethanku/ask-me-for-orca
   ```

   On Linux, run `orca-ide plugin install impinethanku/ask-me-for-orca`. The `orca` command there belongs to the GNOME screen reader.

Other agents' questions open popups from here on. The next steps are for Claude Code.

3. Open the **Ask Me** panel in Orca and press **Connect**.

<img src="media/connect.png" alt="The connection box with two parts explained: the connection status and the Connect button">

4. Check the file and press **Change the file**. Claude Code can only open popups through hooks in its own settings, so Ask Me adds four there.

<img src="media/confirm.png" alt="The confirmation with two parts explained: the settings file that will change and the Change the file button">

5. Start a new Claude Code chat. Chats that were already open keep their old setup.

Press **Preview popup** to see one right away.

## Settings

Press **Settings** in the panel. The same settings are in Orca Settings → Plugins → Ask Me.

<img src="media/settings-1.png" alt="The first half of the settings with each one explained: language, which questions, other chats' questions in Orca, skipped apps, add a running app, and skipped folders">

<img src="media/settings-2.png" alt="The second half of the settings with each one explained: time limit, two away times, answer in the app, image folder, and disconnect">

If a setting has an invalid value, you'll see an error next to the field.

The popup and the panel come in English and Korean. The panel follows Orca's light or dark theme, and the popup is always dark.

<img src="media/themes.png" alt="The panel in Orca's light theme and dark theme, side by side">

## What stays on your computer

On Windows, Ask Me downloads Microsoft's WebView2 files from NuGet once, the first time it runs. Apart from that, its one network request asks GitHub once a day whether a newer version is out, and sends nothing about you or your questions. You can turn it off in Settings. Your answers go to the agent that asked, and these files stay on your computer:

| What | Where |
| --- | --- |
| Your last 20 popups, with the first 200 characters of each question | `~/.ask-popup-orca` |
| What GitHub last said about new versions, and the version you last saw in Settings | `~/.ask-popup-orca` (`update.json`, `update-seen.txt`) |
| Unsent answers, including replies saved when the question was already answered in the chat | Text files in the same folder as pasted images. The panel opens them. |
| Images you pasted | `~/.claude/ask_popup_attachments`, or the folder you set |

You can remove old history entries and saved drafts when you no longer need them. Remove the plugin before deleting the entire `~/.ask-popup-orca` directory.

## Shortcuts

| Where | Press | What it does |
| --- | --- | --- |
| Popup | `Ctrl+Enter` (`⌘Enter` on a Mac) | Sends your answer |
| Popup | `Esc` | Closes the popup |
| Popup | `Ctrl+V` (`⌘V` on a Mac) | Adds an image |
| Orca commands | **Ask Me: Open the folded popup or recent popups** | Opens a folded popup, or the panel if there isn't one |
| Orca commands | **Ask Me: Preview the popup** | Opens a sample |

<details>
<summary><b>What Connect changes on your computer</b></summary>

Connect adds four hooks (`PreToolUse`, `Stop`, `UserPromptSubmit`, `PostToolUse`) to `~/.claude/settings.json`. It shows you the file first, saves a `.bak` copy and leaves your other hooks as they are. If only some of the hooks are there, the panel says how many.

If another copy of Ask Me is connected, this one takes its place. Disconnecting puts the other one back.

For the other agents, Ask Me reads the questions from Orca on your computer and changes nothing. **Answer OpenCode in the popup** adds one file, `ask-me.js`, to `~/.config/opencode/plugins`. Turning it off removes the file.

The popup files are copied to `~/.ask-popup-orca/app`, so the hooks keep working after a plugin update.

On Windows the popup uses the WebView2 runtime, and without it a plain Windows window opens instead. On a Mac it uses WebKit, and on Linux GTK and WebKitGTK.

</details>

<details>
<summary><b>Remove it</b></summary>

1. In the panel, press **Settings**, then **Disconnect Claude Code**. This takes the four hooks out. If **Answer OpenCode in the popup** is on, turn it off too.
2. Remove the plugin in Orca Settings → Plugins.
3. Delete `~/.ask-popup-orca`.

Removed the plugin first? On Windows, run this in PowerShell:

```powershell
python "$env:USERPROFILE\.ask-popup-orca\app\manage_hooks.py" uninstall
```

On macOS or Linux:

```sh
python3 ~/.ask-popup-orca/app/manage_hooks.py uninstall
```

</details>

<details>
<summary><b>Something isn't working</b></summary>

- **No popup?** Check that the panel says it's connected and the switch is on, then start a new chat.
- **Two questions with the same text?** Claude Code asks those itself.
- **OpenCode only shows the question?** Check that it's version 2.5 or newer, turn on **Answer OpenCode in the popup**, and reopen OpenCode. OpenCode running in a terminal outside Orca needs this switch for any popup at all.
- **The Orca chat says "Cancelled" after you answered OpenCode?** Your answer still got there. OpenCode takes it and Orca closes its own question box.
- **Popups still open after you turned the plugin off?** This can happen if you quit Orca within a few seconds of turning it off. Start Orca again and they stop.
- **Using RivaTuner Statistics Server (RTSS) on Windows?** Its overlay can crash the popup a few seconds after it opens, and a plain window takes over. In RTSS, press **Add**, pick `msedgewebview2.exe` (in `C:\Program Files (x86)\Microsoft\EdgeWebView\Application\<version>`) and set **Application detection level** to **None**. RTSS then skips every app window that uses WebView2. Your games aren't affected.
- The log is `claude_ask_popup.log` in your temp folder (`%TEMP%` on Windows, `$TMPDIR` on a Mac, `/tmp` on Linux).

</details>

## More for Orca

- [CoT](https://github.com/impinethanku/cot-for-orca): keep your agent's thoughts open beside the chat
- [Speak to Me](https://github.com/impinethanku/speak-to-me-for-orca): hear new replies read aloud

## Feedback

If you find a bug or have a suggestion, please leave an [issue](https://github.com/impinethanku/ask-me-for-orca/issues).

## License

© 2026 impinethanku · [MIT License](LICENSE)

Ask Me uses Microsoft WebView2 and includes the Geist font. Their licenses are in [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt).

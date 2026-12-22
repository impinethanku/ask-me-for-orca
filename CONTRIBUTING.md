# Contributing

Issues and pull requests are welcome, in English or Korean. For anything bigger than a fix, open an issue first so we can agree on it.

You need Orca 1.4.248 or newer and, as in the README, Python 3.10 or newer on Windows or Python 3.9 or newer on macOS and Linux. From the repository folder, run the tests with the command for your OS under [Tests on each OS](#tests-on-each-os), then:

```sh
orca plugin types .
orca plugin test .
orca plugin validate .
```

On Linux, run them as `orca-ide plugin types .`, `orca-ide plugin test .` and `orca-ide plugin validate .`: `orca` there is the GNOME screen reader.

Pull requests run the tests in `test/` on Windows and Ubuntu without Orca, using `scripts/orca_testing.mjs` in place of `orca/testing`. To run them the same way, use Node 24 or newer: `node --import ./scripts/orca_testing.mjs --test "test/*.test.ts"`. If your test needs more of `orca/testing`, add it to that file and to `test/host.test.ts`.

To try your copy, add the folder under Settings → Plugins → Development folders.

## Tests on each OS

`scripts/check_ran.py` runs every test under `popup/` and fails when a test fails, when a test in `scripts/expected_tests.json` didn't run, or when a test was skipped on an OS that `scripts/allowed_skips.json` doesn't list for it. Pull requests run it on Windows, Ubuntu 24.04 and macOS 15.

| OS | Command | Runs for real |
|---|---|---|
| Windows | `python scripts/check_ran.py` | The WebView2 popup, the fallback window and placement, off-screen |
| macOS | `/usr/bin/python3 scripts/check_ran.py` | The macOS popup window, off-screen |
| Linux | `GDK_BACKEND=x11 LIBGL_ALWAYS_SOFTWARE=1 ASK_ME_REQUIRE_GTK=1 xvfb-run -a -s "-screen 0 1280x1024x24" /usr/bin/python3 scripts/check_ran.py` | The GTK popup, on a virtual screen only |

On Windows, add this folder to Orca once first (see above): the plugin downloads the WebView2 files into `~/.ask-popup-orca/app/wv2`, and the popup tests borrow them from there.

Use the system Python (`/usr/bin/python3`) on Linux: a virtual environment's `python3` can't import `python3-gi`. On Linux the tests also need `python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1 libxss1 xvfb openbox x11-utils x11-apps xdotool xclip scrot fonts-noto-cjk`.

- A skip in `allowed_skips.json` means the test can't run on that OS, such as the macOS window on Windows. Any other skip fails the check.
- After you add, rename or remove a test, run the command for your OS with `--update-expected` added and commit the changed list. GTK tests are found only on Linux, so update their IDs there.
- `--update-expected` doesn't touch `allowed_skips.json`. A new test that can't run on some OS (a GTK test on Windows and macOS, say) needs its ID there, with each such OS.
- The tests use a temporary folder, so your Claude Code settings aren't touched.
- Use made-up questions in tests, issues and screenshots.
- Screen text comes in English and Korean. If you only know one, leave the other to us.

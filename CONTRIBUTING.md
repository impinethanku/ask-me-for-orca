# Contributing

Issues and pull requests are welcome, in English or Korean. For anything bigger than a fix, open an issue first so we can agree on it.

You need Windows, Python 3.10 or newer and Orca 1.4.248 or newer. From the repository folder:

```sh
cd popup
python -m unittest test_ask_popup
cd ..
orca plugin types .
orca plugin test .
orca plugin validate .
```

To try your copy, add the folder under Settings → Plugins → Development folders.

- The tests use a temporary folder, so your Claude Code settings aren't touched.
- Use made-up questions in tests, issues and screenshots.
- Screen text comes in English and Korean. If you only know one, leave the other to us.

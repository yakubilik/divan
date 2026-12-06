# Rules for everybody

These hold for every agent on this computer, the admin's included.

## Clean up when you are done

- Delete the temporary files you made; write them to `$TMPDIR`, never into a
  project folder.
- Stop what you started in the background: dev servers, watchers, browsers.
- Delete only what you made yourself.

## Browser

- Use the shared one: `/opt/browsers/chrome-bin`, with a profile of your own:
  `--user-data-dir="$HOME/.divan/browser/<name>"`.
- For a DevTools port pass `--remote-debugging-port=0`; any other number
  outside your own range is refused. Without a screen, add `--headless=new`.

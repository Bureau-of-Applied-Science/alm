# P4b: your own picture, chosen from the control module

Status: **draft** 2026-11-28. Not to be built until the decisions in section 9 are settled and this line says
`ready`. Depends on P4. Independent of P5 to P7.

## 1. Goal

A person adds the G4 picture from the control module: tap `G4`, pick a file, see it. Nobody needs to know a
directory name, and no key says `NO IMAGE` without saying what to do next. On a Chromebook the browser's file
picker reaches "My files", so nothing has to be copied into the Linux container first.

## 2. Non-goals

- More than one picture, a gallery, slideshows, or glass by time of day.
- Cropping, positioning or adjusting the smoke. The darkening layer stays fixed (DESIGN 4.8, 4.10).
- A picker in the TUI or on the extension's options page.
- The `alm pref` command (P5). If P5 wants a command for this, it writes the same file.

## 3. Starting point (2026-11-28)

- `alm/web.py` `glass_image()` returns the first of `glass.webp`, `glass.jpg`, `glass.png` in the config directory
  (`$XDG_CONFIG_HOME/alm`, else `~/.config/alm`) that is at most `GLASS_MAX` (8 MB). `GET /glass-image` serves it,
  without a token, with `Cache-Control: no-cache`.
- `glass_image: true|false` is added to the snapshot in `alm/web.py`. Nothing announces a change, so a file copied
  in appears only after the page reconnects or reloads.
- `web/js/module.js`: with no picture the G4 key is disabled and reads `G4 No image`; the `G` key skips it, and a
  stored `glass: g4` falls back to G1 on the page.
- `web/css/glass/g4.css` sets `--image:url('/glass-image')`.
- `python-multipart` is not a dependency.
- The picture is not a preference: `alm/prefs.py` `glass` only selects `g1` to `g4`.

## 4. Design

### 4.1 Where it lives

The file stays in the config directory, as built. It is a file a person may place by hand, and it must survive
deleting the history database. (`docs/PLAN.md` 7 used to say the data directory; corrected.)

### 4.2 Server

| Request | Does |
|---|---|
| `POST /glass-image` | The body is the raw image (no multipart). Writes it, then removes the other `glass.*` files |
| `DELETE /glass-image` | Removes every `glass.*` file |
| `GET /glass-image` | Unchanged |

Rules for the two writing requests:

- The token is required when one is set, as for `/api/state`.
- The request must carry the header `X-ALM: glass`, and an `Origin` header, when present, must match `Host`. A
  custom header forces a preflight that another site cannot pass (no CORS is configured).
- The type comes from the first bytes (PNG, JPEG or WebP), never from the name or `Content-Type`. Anything else is
  415. Over `GLASS_MAX` is 413, enforced while reading, not after.
- Write to a temporary file in the same directory (mode 600), then rename. A failed write leaves the old picture.
- The path is fixed by the server. No part of the request names a file.
- After a change, every client gets the event `glass_image{present, rev}`; `rev` is the file's modification time.
  The snapshot gains `glass_rev`.

### 4.3 Page

- GLASS bank, no picture: the key reads `G4 Add picture` and is enabled. It opens the file picker.
- With a picture: `G4 Image` selects it, and two small keys follow, `Change` and `Remove`. `Remove` takes a second
  tap to confirm (`Sure?`, 3 s).
- Adding a picture also selects G4.
- Before upload the page scales the picture to at most 2560 px on its long side and encodes WebP, so a phone photo
  fits the limit. If the browser cannot decode the file, the key's line says so.
- The CSS address carries `?rev=` so a changed picture shows at once on every client.
- The module does not fold while the file dialog is open.
- In screensaver mode `Add`, `Change` and `Remove` are not drawn (a file dialog would leave fullscreen); without a
  picture the key reads `G4 No image`, disabled, as today.
- A refusal (415, 413, 401, write error) shows as one line in the GLASS bank.
- `G` still skips G4 when there is no picture. It never opens a dialog.

## 5. Compatibility

A file copied by hand keeps working, with the same precedence. No database change, no collector redeploy, no
extension change. The README gains one sentence and keeps the file path. README media are regenerated if the GLASS
bank looks different in them.

## 6. Steps

1. Server: the two requests, type sniffing, atomic write, `rev`, the event. Tests in `tests/test_web.py`.
2. Page: the `rev` address and live update from the event.
3. Page: `Add`, `Change`, `Remove`, scaling, refusal line, screensaver rule.
4. Legibility states, README, ARCHITECTURE, DESIGN 4.8, "As built".

## 7. Acceptance

- Web tests: each type accepted; wrong bytes with an image name refused; oversize refused with the old file intact;
  missing token, missing `X-ALM` and foreign `Origin` refused; delete; precedence; a second client gets the event.
- Playwright (with a temporary `XDG_CONFIG_HOME`, never the real one): add, change, remove; G4 selected after add;
  module stays open during the dialog; no writing keys in screensaver mode.
- `tests/test_legibility.py` covers the new keys and the refusal line; G4 over a bright picture still passes.
- By eye on the device: pick from "My files"; a phone photo; the picture at DIM 1 and 3.

## 8. Risks

- **A new way to write to disk over HTTP.** Fixed path, fixed types, size cap, token, preflight header. On a
  non-loopback bind without a token anyone on the network could replace the picture, as they can already steer
  ALM; the existing startup warning covers it.
- **DNS rebinding** could pass the `Origin` check on a loopback bind. It could already open the WebSocket; checking
  `Host` for the whole server is a separate change, not part of this phase.
- **A huge image stalls the page** while scaling. Decode with `createImageBitmap` and refuse over 50 MB before
  reading.

## 9. Open questions (settle before `ready`)

| # | Question | Proposal |
|---|---|---|
| 1 | Upload from the module, or only a hint saying where to copy the file? | Upload. The hint still leaves a Chromebook user moving files into Linux |
| 2 | Scale in the browser, or upload as is and refuse over 8 MB? | Scale |
| 3 | May `Remove` and `Change` delete a file the person placed by hand? | Yes, after the second tap for `Remove` |

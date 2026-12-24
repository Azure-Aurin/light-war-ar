# Light War AR

Light War AR is a browser-based augmented-reality arena game. It combines a Three.js 3D scene with camera-based aiming, device movement/orientation tracking, optional WebXR AR, and a Python multiplayer server.

> **File names used by this project**
>
> - `sea.py` → `server.py`
> - `i.html` → `index.html`
>
> Keep `server.py` and `index.html` in the same directory.

## Features

- **AR play:** Attempts to use WebXR `immersive-ar` when supported, with a camera and device-sensor fallback.
- **Movement and aiming:** Uses device movement/orientation on mobile; desktop controls are also available.
- **Multiplayer rooms:** Four server rooms are listed by the backend:
  - Server 1: 1v1 player-versus-player, up to 2 players.
  - Servers 2–4: arena mode with drone gameplay, up to 16 players each.
- **Game HUD:** Health, score, kills/deaths, room information, hit feedback, and a kill feed.
- **Respawning:** Five-second cooldown configured for all rooms.
- **Invite link:** Uses the device share sheet when available, or copies the page URL.
- **Generated HTTPS certificate:** The Python server attempts to create a local self-signed certificate with OpenSSL so supported mobile browser features can run in a secure context.

## Project structure

```text
light-war-ar/
├── server.py       # Python HTTP/HTTPS server and game API
├── index.html      # Game interface, Three.js scene, and client-side logic
├── cert.pem        # Generated automatically for HTTPS
├── key.pem         # Generated automatically for HTTPS
└── .cert_ips       # Generated certificate IP tracking file
```

The certificate files and `.cert_ips` are generated at runtime; they do not need to be created manually.

## Requirements

- Python 3.7 or newer.
- OpenSSL for automatic HTTPS certificate generation.
  - If OpenSSL is unavailable, the HTTP server can still start.
- A modern browser.
- For mobile AR/camera play, use a supported mobile browser and grant camera and motion/orientation permissions.
- Internet access is required to load Three.js from jsDelivr:
  `https://cdn.jsdelivr.net/npm/three@0.187.0/build/three.module.js`

No third-party Python packages are required; the backend uses Python's standard library.

## Setup

1. Put the renamed files in one folder:

   ```text
   server.py
   index.html
   ```

2. **Update the HTML filename in `server.py`.** Change:

   ```python
   INDEX_FILE = os.path.join(BASE_DIR, "i.html")
   ```

   to:

   ```python
   INDEX_FILE = os.path.join(BASE_DIR, "index.html")
   ```

3. In `server.py`, update the page route so it serves the renamed file. Change:

   ```python
   if path in ("/", "/i.html"):
   ```

   to:

   ```python
   if path in ("/", "/index.html"):
   ```

   These two updates are necessary: renaming the files alone will otherwise leave the backend looking for `i.html`.

## Run the server

Open a terminal in the project directory and run:

```bash
python server.py
```

On systems where Python 3 is invoked as `python3`:

```bash
python3 server.py
```

By default, the server uses:

- HTTP: `8000`
- HTTPS: `8443`

The HTTP port can be overridden with the `PORT` environment variable. The HTTPS port is currently fixed at `8443`.

Open the local game on the computer running the server:

```text
http://localhost:8000
```

For another device on the same Wi-Fi network, use the LAN address printed by the server:

```text
https://YOUR_LOCAL_IP:8443
```

If HTTPS certificate generation is unavailable, the server prints an HTTP fallback address. Camera and AR features may be restricted on another device when using plain HTTP because browsers generally require a secure context for these APIs.

### HTTPS certificate warning

The server creates a **self-signed** certificate. A browser may display a certificate privacy warning when you first visit the HTTPS address. This certificate is intended for local development/testing, not public production deployment. Do not treat it as a publicly trusted certificate.

## Controls

### Mobile

- Turn the phone sideways for the intended landscape layout.
- Follow the in-game prompts to grant camera and motion/orientation permissions.
- Use the on-screen controls and movement/aiming interface.
- Use the in-game buttons to fire, reload, change level, or switch weapons.

### Desktop

- Click to aim / capture the mouse.
- Hold `E`, `Space`, or the left mouse button to fire.
- `W`, `A`, `S`, `D`: move.
- `R`: reload.
- `Q`: change level.
- `Esc`: release the mouse.

## Server configuration

The main configuration is near the top of `server.py`:

| Setting | Default | Purpose |
|---|---:|---|
| `HTTP_PORT` | `PORT` environment variable or `8000` | HTTP listening port |
| `HTTPS_PORT` | `8443` | HTTPS listening port |
| `PLAYER_TIMEOUT_SEC` | `12.0` | Time before an inactive player is removed |
| `SHIELD_SEC` | `2.0` | Spawn protection duration |
| `ARENA_RADIUS` | `18.0` | Arena movement boundary |
| `MAX_SHOT_RANGE` | `25.0` | Maximum 3D shot range |

Room capacities and modes are defined in the `SERVERS` dictionary. The current respawn cooldown is five seconds for all four rooms.

## Backend API

The browser and Python server communicate through JSON endpoints:

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/` | Serves `index.html` |
| `GET` | `/index.html` | Serves `index.html` |
| `GET` | `/api/servers` | Returns the available rooms and player counts |
| `POST` | `/api/join` | Joins a room and creates a player session |
| `POST` | `/api/sync` | Updates player state and processes game events |
| `POST` | `/api/leave` | Removes a player from a room |
| `GET` | `/favicon.ico` | Returns an empty favicon response |

The POST endpoints accept JSON request bodies. The server returns JSON responses.

## Troubleshooting

**The page does not load**
- Confirm that `server.py` and `index.html` are in the same directory.
- Confirm that `INDEX_FILE` points to `index.html`.
- Confirm that the route accepts `/` and `/index.html`.
- Check that port `8000` is not already in use.

**The game reports that a room cannot be reached**
- Keep the Python server running while playing.
- Check that the device can reach the computer hosting the server.
- On a local network, check firewall rules for the selected port.

**Camera, motion sensors, or AR do not start**
- Use HTTPS on a supported browser, or localhost on the same device.
- Grant camera and motion/orientation permissions.
- Check browser support for WebXR `immersive-ar`; the game includes a non-WebXR fallback, but browser/device support still varies.
- Use a trusted HTTPS setup for regular deployment; the generated certificate is self-signed.

**Three.js does not load**
- Check the internet connection and access to the jsDelivr CDN URL used in `index.html`.

**OpenSSL is not installed**
- Install OpenSSL for your operating system if you need the server's automatic HTTPS setup.
- The backend can still start its HTTP listener without OpenSSL, but mobile browser APIs may be limited over LAN HTTP.

## Notes

- This project is designed for local play/testing. The built-in server is a lightweight development server, not a hardened public deployment server.
- Player and room state is held in server memory. Restarting the Python process clears active sessions and game state.
- The backend binds to `0.0.0.0`, making it reachable from other devices on the network when firewall rules permit.
- The frontend imports Three.js from a CDN, so an internet connection is needed unless you change the import to a locally hosted copy.

## License

No license is specified in the supplied project files. Add a `LICENSE` file if you intend to distribute the project with explicit reuse terms.

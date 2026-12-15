# Cloud console (React + Vite)

Web console for the GPU simulation platform, with four views:

- **Infrastructure**: the GPU nodes and the free room, refreshed every few seconds.
- **Catalog**: the environments the user can start, grouped into robotics and geoinformatics.
- **Active studio**: the running session, with its desktop, ROS 2 settings, +15 min, stop and events.
- **Workspace**: saved files, usage over the last 30 days and past sessions.

The browser only talks to the FastAPI bridge in `../91-WEB-POC/app.py`, the same one the PoC uses.
The bridge handles accounts and sessions through simcloud-api, and reads the nodes, capacity, usage
and history from the orchestrator. The console has no users of its own.

**Demo mode** (the button in the header) shows made-up data from `src/demo.js`, for the
presentation. It does not call the server.

## Run it in development

It needs the bridge running on `127.0.0.1:8001`, with access to the orchestrator and to simcloud-api:

```bash
cd ../91-WEB-POC
SIM_API_URL=http://127.0.0.1:8000/v1 SIM_API_TOKEN=... SIMCLOUD_API_URL=http://127.0.0.1:8100 \
  uvicorn app:app --host 127.0.0.1 --port 8001
```

Then the console:

```bash
npm install
npm run dev        # http://127.0.0.1:5173, Vite forwards /api to the bridge
```

## Known limits

- The desktop only opens inside the page if the console runs on the same site as the desktop
  (`*.guillemfustier.com`). The desktop's cookie is `SameSite=Lax`, so the browser does not send it
  inside an iframe from another site. From `127.0.0.1`, use **Nueva pestaña** (new tab), which asks for a fresh
  single-use link.
- Profile, plans, roles and the users panel were removed when accounts moved to simcloud-api,
  because it has none of these yet.
- Events only reach the bridge the orchestrator sends its webhooks to (`SIM_WEBHOOK_URL`).

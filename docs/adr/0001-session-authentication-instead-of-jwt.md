---
status: accepted
---

# Session authentication for the portals and the JSON API

The approved deliverables (D3, D4) specify JWT on the REST endpoints. For the proof of concept the portals and the JSON API share Django session cookies with CSRF protection and one set of role checks; no tokens are issued. This is a deliberate deviation from the deliverables: a non-browser API client would need a session, so revisit it if external clients appear.

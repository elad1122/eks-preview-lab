"""Preview App: a tiny service that shows which environment it runs in.

Every pull request gets its own copy (namespace `pr-<N>`, served at `/pr-<N>/`),
with its own S3 bucket reached through EKS Pod Identity. The page makes it easy to
see that the right commit, namespace and IAM wiring are live.

Configuration (all optional):
  ENV_NAME       environment label, e.g. "pr-42" or "dev"     (default "local")
  GIT_SHA        commit being served                          (default "unknown")
  BASE_PATH      URL prefix, e.g. "/pr-42" behind a shared ALB (default "")
  NOTES_BUCKET   S3 bucket for notes; memory is used if unset
  AWS_REGION     region of the bucket
  POD_NAME, POD_NAMESPACE, NODE_NAME   injected by Kubernetes (downward API)
"""

from __future__ import annotations

import os
import platform
import socket
from datetime import datetime, timezone

from flask import Blueprint, Flask, jsonify, redirect, render_template_string, request, url_for

import storage

PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{{ info.env }} · Preview App</title>
  <style>
    :root { --bg:#0b1020; --card:#141c3a; --line:rgba(148,163,255,.16); --text:#e7eaf6; --muted:#9aa3c7; --accent:#7c8cff; --ok:#4ade80; --bad:#f87171; }
    * { box-sizing:border-box } body { margin:0; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--text); line-height:1.5 }
    main { width:min(860px,100% - 32px); margin:40px auto }
    .env { display:inline-block; padding:6px 14px; border-radius:999px; font-weight:700; background:{{ env_color }}; color:#0b1020 }
    h1 { margin:14px 0 4px; font-size:34px } .muted { color:var(--muted) }
    .card { background:var(--card); border:1px solid var(--line); border-radius:16px; padding:22px; margin-top:20px }
    table { width:100%; border-collapse:collapse } td { padding:8px 0; border-bottom:1px solid var(--line); vertical-align:top }
    td:first-child { color:var(--muted); width:38% } code { font-family:ui-monospace,Consolas,monospace; font-size:14px; word-break:break-all }
    .ok { color:var(--ok) } .bad { color:var(--bad) }
    form { display:flex; gap:10px; margin-top:12px } input[type=text] { flex:1; padding:11px 12px; border-radius:10px; border:1px solid var(--line); background:#0f1630; color:var(--text) }
    button { padding:11px 18px; border:0; border-radius:10px; background:var(--accent); color:#fff; font-weight:600; cursor:pointer }
    ul { padding-left:18px } li { margin:6px 0 } .err { color:var(--bad); margin-top:8px }
  </style>
</head>
<body>
<main>
  <span class="env">{{ info.env }}</span>
  <h1>Preview App</h1>
  <p class="muted">An ephemeral environment created by a pull request, served from EKS.</p>

  <section class="card">
    <h2>Where am I running?</h2>
    <table>
      <tr><td>Environment</td><td><code>{{ info.env }}</code></td></tr>
      <tr><td>Commit</td><td><code>{{ info.git_sha }}</code></td></tr>
      <tr><td>Namespace</td><td><code>{{ info.namespace }}</code></td></tr>
      <tr><td>Pod</td><td><code>{{ info.pod }}</code></td></tr>
      <tr><td>Node</td><td><code>{{ info.node }}</code></td></tr>
      <tr><td>Started</td><td><code>{{ info.started_at }}</code></td></tr>
      <tr><td>Storage</td><td><code>{{ info.storage.location }}</code></td></tr>
      <tr><td>Storage access (IAM)</td>
          <td>{% if info.storage.ok %}<span class="ok">✔ reachable</span>{% else %}<span class="bad">✘ {{ info.storage.detail }}</span>{% endif %}</td></tr>
    </table>
  </section>

  <section class="card">
    <h2>Notes</h2>
    <p class="muted">Saved to this environment's own {{ "S3 bucket" if info.storage.kind == "s3" else "memory" }}. Another PR can't see them.</p>
    <form method="post" action="{{ url_for('preview.add_note') }}">
      <input type="text" name="text" maxlength="{{ max_len }}" placeholder="Write a note…" required>
      <button type="submit">Save</button>
    </form>
    {% if error %}<p class="err">{{ error }}</p>{% endif %}
    {% if notes %}
      <ul>{% for n in notes %}<li>{{ n.text }} <span class="muted">— {{ n.created_at }}</span></li>{% endfor %}</ul>
    {% else %}<p class="muted">No notes yet.</p>{% endif %}
  </section>
</main>
</body>
</html>"""


def _normalize_base_path(value: str | None) -> str:
    value = (value or "").strip().rstrip("/")
    if value and not value.startswith("/"):
        value = "/" + value
    return value


def _env_color(env: str) -> str:
    if env.startswith("pr-"):
        return "#fbbf24"  # amber: temporary
    if env in ("prod", "production"):
        return "#f87171"
    return "#4ade80"


def create_app(env: dict[str, str] | None = None, store=None) -> Flask:
    env = dict(os.environ if env is None else env)
    base_path = _normalize_base_path(env.get("BASE_PATH"))
    store = store or storage.from_env(env.get("NOTES_BUCKET"), env.get("AWS_REGION"))
    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    app = Flask(__name__)
    app.config["JSON_SORT_KEYS"] = False
    bp = Blueprint("preview", __name__)

    def info() -> dict:
        ok, detail = store.check()
        return {
            "env": env.get("ENV_NAME", "local"),
            "git_sha": env.get("GIT_SHA", "unknown"),
            "namespace": env.get("POD_NAMESPACE", "n/a"),
            "pod": env.get("POD_NAME", socket.gethostname()),
            "node": env.get("NODE_NAME", "n/a"),
            "python": platform.python_version(),
            "started_at": started_at,
            "base_path": base_path or "/",
            "storage": {"kind": store.kind, "location": store.describe(), "ok": ok, "detail": detail},
        }

    def render(error: str | None = None, status: int = 200):
        i = info()
        notes = []
        if i["storage"]["ok"]:
            try:
                notes = store.list()
            except Exception as exc:  # noqa: BLE001
                error = error or f"Couldn't read notes: {type(exc).__name__}"
        html = render_template_string(
            PAGE, info=i, notes=notes, error=error, env_color=_env_color(i["env"]), max_len=storage.MAX_NOTE_LENGTH
        )
        return html, status

    @bp.get("/")
    def index():
        return render()

    @bp.post("/notes")
    def add_note():
        try:
            store.add(request.form.get("text", ""))
        except ValueError as exc:
            return render(error=str(exc), status=400)
        except Exception as exc:  # noqa: BLE001 - e.g. AccessDenied when IAM is wrong
            return render(error=f"Couldn't save the note: {type(exc).__name__}", status=502)
        return redirect(url_for("preview.index"), code=303)

    @bp.get("/api/info")
    def api_info():
        return jsonify(info())

    @bp.get("/api/notes")
    def api_notes():
        return jsonify([n.__dict__ for n in store.list()])

    @bp.post("/api/notes")
    def api_add_note():
        payload = request.get_json(silent=True) or {}
        try:
            note = store.add(str(payload.get("text", "")))
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        return jsonify(note.__dict__), 201

    # Liveness: the process is up. Readiness: it can serve (doesn't depend on S3,
    # so a broken IAM setup shows on the page instead of hiding the pod).
    @bp.get("/healthz")
    def healthz():
        return jsonify(status="ok")

    @bp.get("/readyz")
    def readyz():
        return jsonify(status="ready")

    app.register_blueprint(bp, url_prefix=base_path or None)

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        return resp

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))

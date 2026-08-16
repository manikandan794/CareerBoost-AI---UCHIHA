"""
Reusable route-protection decorators.

Both decorators do more than check "is a user_id present in the
cookie" — they also confirm that user_id still refers to a real row
in the `users` table before letting the view run. This matters
because a session cookie can outlive the account it points to (the
SQLite file was recreated on a redeploy, an admin removed the
account, etc.). Every INSERT in this codebase that writes
`session["user_id"]` into a child table (ai_conversations, gd_sessions,
...) relies on that id existing — inserting a dangling id trips the
`FOREIGN KEY constraint failed` error and, if unhandled, becomes a
raw 500. Validating the user here, once, before any view body runs,
is what prevents that everywhere at once instead of route-by-route.
"""

from functools import wraps
from flask import session, redirect, url_for, flash, abort, jsonify, request, g

from models.db import get_db


def _wants_json():
    """True for JSON/XHR-style API calls, where a redirect to /login is
    useless — the frontend expects an {ok, error} body it can show."""
    if request.path.startswith("/api/"):
        return True
    accept = request.headers.get("Accept", "")
    return request.is_json or ("application/json" in accept and "text/html" not in accept)


def _current_user_row():
    """The logged-in user's row, or None if there's no session or the
    session's user_id no longer exists. Cached on `g` for the request."""
    if "user_id" not in session:
        return None
    if not hasattr(g, "_current_user_row"):
        db = get_db()
        g._current_user_row = db.execute(
            "SELECT * FROM users WHERE id = ?", (session["user_id"],)
        ).fetchone()
    return g._current_user_row


def _reject_unauthenticated():
    if _wants_json():
        return jsonify({"ok": False, "error": "Please log in to continue."}), 401
    flash("Please log in to continue.", "warning")
    return redirect(url_for("auth.login"))


def _reject_invalid_session():
    """The cookie has a user_id, but that user no longer exists.
    Clear the stale session outright — never proceed to a database
    write with an id that isn't there, and never silently invent a
    replacement account."""
    session.clear()
    if _wants_json():
        return jsonify({
            "ok": False,
            "error": "Your session has expired or your account is no longer available. Please log in again.",
        }), 401
    flash("Your session has expired. Please log in again.", "warning")
    return redirect(url_for("auth.login"))


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            return _reject_unauthenticated()
        if _current_user_row() is None:
            return _reject_invalid_session()
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            return _reject_unauthenticated()
        user = _current_user_row()
        if user is None:
            return _reject_invalid_session()
        if not user["is_admin"]:
            abort(403)
        return view(*args, **kwargs)
    return wrapped

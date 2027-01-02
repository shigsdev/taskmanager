"""Tests for the global Flask error handlers (#50, ADR-031).

These verify that ANY exception escaping per-route handlers lands as a
JSON response with a useful (sanitized) message + the request_id, NOT
as Flask's default opaque 500. Without this, bug #52 surfaced as a
"Save failed:" alert with a blank message because the underlying
psycopg `InvalidTextRepresentation` had no JSON shape.
"""
from __future__ import annotations

import uuid

import pytest

# --- Request id (the correlation token) ------------------------------------


@pytest.fixture
def stamped(app):
    """The app with the real request-id hook. ``configure_logging`` adds it
    everywhere except under TESTING, so without this every ``request_id``
    here is "" and a test can't tell a working lookup from a broken one."""
    from logging_service import _before_request

    app.before_request(_before_request)
    return app


class TestRequestIdReachesTheUser:
    """The id in an error must be the one on its ``app_logs`` rows. It was
    always "" in prod: the hook stamps ``flask.g`` and the handler read
    ``request``. The old tests only asked for "a string", so "" passed."""

    def test_uncaught_error_carries_the_stamped_id(self, stamped, authed_client):
        @stamped.route("/api/_test/rid")
        def _boom():
            raise ValueError("test")

        body = authed_client.get(
            "/api/_test/rid", headers={"X-Request-ID": "abc-123"},
        ).get_json()
        assert body["request_id"] == "abc-123"

    def test_database_error_message_names_the_id(self, stamped, authed_client):
        from sqlalchemy.exc import IntegrityError

        @stamped.route("/api/_test/rid-db")
        def _db():
            raise IntegrityError("INSERT ...", {}, Exception("uq_secret_name"))

        resp = authed_client.get(
            "/api/_test/rid-db", headers={"X-Request-ID": "abc-123"},
        )
        body = resp.get_json()
        assert resp.status_code == 422
        assert "(request_id: abc-123)" in body["error"]
        assert body["request_id"] == "abc-123"
        assert "uq_secret_name" not in resp.get_data(as_text=True)

    def test_framework_404_gets_a_fresh_uuid(self, stamped, client):
        body = client.get("/api/no-such-endpoint").get_json()
        assert str(uuid.UUID(body["request_id"])) == body["request_id"]

    def test_no_hook_still_answers(self, client):
        """Logging off (TESTING / APP_LOG_DISABLE): blank, never a crash."""
        assert client.get("/api/no-such-endpoint").get_json()["request_id"] == ""


# --- HTTPException handler --------------------------------------------------


class TestHTTPExceptionHandler:
    """Werkzeug HTTPException covers framework-raised 4xx/5xx (404 for
    unknown routes, 405 for wrong method, 413 for oversize, etc.). The
    handler should preserve the status code and shape the body as JSON
    for /api/ paths only."""

    def test_404_on_api_returns_json(self, client):
        resp = client.get("/api/no-such-endpoint")
        assert resp.status_code == 404
        body = resp.get_json()
        assert body is not None
        assert "error" in body
        assert body.get("status") == 404

    def test_404_on_html_path_keeps_default_html(self, client):
        """HTML paths use Flask's default error page — wrapping every
        HTML 500 in JSON would break the browser experience."""
        resp = client.get("/no-such-page")
        assert resp.status_code == 404
        # Default Flask 404 is HTML; we know it because content-type
        # isn't application/json
        assert "json" not in (resp.content_type or "").lower()

    def test_wrong_method_on_api_is_a_json_405(self, authed_client):
        resp = authed_client.delete("/api/settings/status")
        assert resp.status_code == 405
        assert resp.get_json()["status"] == 405


# --- Generic uncaught Exception handler ------------------------------------


class TestUncaughtExceptionHandler:
    """Anything not caught by the per-route handlers (or HTTPException
    handler) lands here. Returns a JSON 500 with sanitized message +
    request_id so the user can correlate with logs."""

    def test_uncaught_runtime_error_returns_json_500(self, app, authed_client):
        """Inject a route that raises RuntimeError, hit it, expect JSON
        with the error message (not opaque 500 HTML)."""
        # Add a transient route that always raises
        @app.route("/api/_test/explode", methods=["GET"])
        def _explode():  # noqa: ARG001
            raise RuntimeError("boom!")

        resp = authed_client.get("/api/_test/explode")
        assert resp.status_code == 500
        body = resp.get_json()
        assert body is not None
        # Sanitized message includes the type + first-line of the error
        assert "boom" in body["error"]
        assert body["type"] == "RuntimeError"
        assert "request_id" in body

    def test_egress_error_returns_502_with_message(self, app, authed_client):
        """EgressError (the wrapper used by all external API calls per
        ADR-023) should map to 502 Bad Gateway and pass the existing
        clean message through unchanged. This is the path that fixes
        the SendGrid case from #47/#50."""
        from egress import EgressError

        @app.route("/api/_test/egress", methods=["GET"])
        def _egress():  # noqa: ARG001
            raise EgressError("SendGrid returned HTTP 403: from address not verified")

        resp = authed_client.get("/api/_test/egress")
        assert resp.status_code == 502
        body = resp.get_json()
        assert body is not None
        # The full EgressError message — vendor + status + detail —
        # should be visible to the user. NO hardcoded misleading message.
        assert "SendGrid" in body["error"]
        assert "403" in body["error"]
        assert "not verified" in body["error"]
        assert body["type"] == "EgressError"

    def test_sqlalchemy_data_error_returns_422_without_leaking_orig(
        self, app, authed_client,
    ):
        """SQLAlchemy DataError still maps to 422, but #189 (2026-05-21):
        the response must NOT echo the raw psycopg `e.orig` text — that
        leaks column / constraint / enum names (and sometimes the
        offending value). #52 originally surfaced it on purpose so the
        operator could debug; #189 sanitizes it. The full detail is
        still logged server-side; the operator correlates via the
        request_id, which is both inline in the message and a
        top-level response field."""
        from sqlalchemy.exc import DataError

        @app.route("/api/_test/dataerror", methods=["GET"])
        def _data_err():  # noqa: ARG001
            # Simulate the exact #52 failure mode.
            class FakeOrig(Exception):
                def __str__(self):
                    return "invalid input value for enum projecttype: \"PERSONAL\""
            raise DataError(
                "INSERT INTO projects ...", {}, FakeOrig(),
            )

        resp = authed_client.get("/api/_test/dataerror")
        assert resp.status_code == 422
        body = resp.get_json()
        assert body is not None
        # The raw psycopg detail must NOT reach the client.
        assert "invalid input value" not in body["error"]
        assert "projecttype" not in body["error"]
        assert "PERSONAL" not in body["error"]
        # It IS a recognizable DB-error message + correlatable id.
        assert "Database error" in body["error"]
        assert "request_id" in body["error"]
        assert isinstance(body.get("request_id"), str)

    def test_html_page_error_is_a_plain_500_without_the_detail(
        self, app, authed_client,
    ):
        """A page (not /api/) keeps the browser's error page, and that page
        must not carry the exception text."""
        @app.route("/_test/page")
        def _page():
            raise RuntimeError("secret detail")

        resp = authed_client.get("/_test/page")
        assert resp.status_code == 500
        assert resp.mimetype == "text/html"
        assert b"secret detail" not in resp.data

    def test_message_is_one_short_line(self, app, authed_client):
        @app.route("/api/_test/long")
        def _long():
            raise RuntimeError("x" * 500 + "\nsecond line")

        error = authed_client.get("/api/_test/long").get_json()["error"]
        assert error == "Server error: " + "x" * 200

    def test_blank_exception_names_its_type(self, app, authed_client):
        """str(e) == "" was the original #52 symptom: a blank alert."""
        @app.route("/api/_test/blank")
        def _blank():
            raise KeyError

        error = authed_client.get("/api/_test/blank").get_json()["error"]
        assert error == "Server error (KeyError)"


# --- Digest service refactor (raises instead of swallows) ------------------


class TestDigestSmtpErrorPropagation:
    """digest_service.send_digest() previously caught Exception → False,
    killing all send-error context (the user saw one hardcoded message
    regardless; that was the retired SendGrid path). Now it raises
    EgressError from the SMTP sender, which the global handler shapes
    into a 502 JSON response. ADR-031, ADR-035."""

    def test_smtp_exception_raises_egress_error_without_password(self, monkeypatch):
        """When smtplib raises (e.g. an auth failure), _smtp_send must
        wrap it in EgressError with the SMTP status code — and NEVER leak
        the password into the surfaced message."""
        import smtplib
        from unittest.mock import MagicMock

        from digest_service import _smtp_send
        from egress import EgressError

        smtp_instance = MagicMock()
        cm = MagicMock()
        cm.__enter__.return_value = smtp_instance

        class _AuthError(Exception):
            smtp_code = 535

        smtp_instance.login.side_effect = _AuthError("bad creds hunter2secret")
        monkeypatch.setattr(smtplib, "SMTP", lambda *a, **k: cm)

        try:
            _smtp_send(
                host="smtp.example.com",
                port=587,
                username="u@gmail.com",
                password="hunter2secret",
                from_email="u@gmail.com",
                to_email="to@x",
                subject="Subject",
                body_text="Body",
                body_html="<p>Body</p>",
            )
        except EgressError as e:
            msg = str(e)
            assert "535" in msg
            assert "hunter2secret" not in msg  # password never leaks
        else:
            raise AssertionError("expected EgressError to be raised")

    def test_send_digest_propagates_egress_error(self, app, monkeypatch):
        """send_digest() should NOT catch the EgressError from _smtp_send —
        it should propagate so the API layer's global error handler can
        shape it. (Previously it caught Exception → False, the bug.)"""
        from digest_service import send_digest
        from egress import EgressError

        def _raise(**kwargs):
            raise EgressError("SMTP send failed: SMTPAuthenticationError (code 535)")

        monkeypatch.setattr("digest_service._smtp_send", _raise)
        monkeypatch.setenv("SMTP_USERNAME", "u@gmail.com")
        monkeypatch.setenv("SMTP_PASSWORD", "fake-app-password")

        with app.app_context():
            try:
                send_digest(to_email="user@example.com")
            except EgressError as e:
                assert "535" in str(e)
            else:
                raise AssertionError("EgressError should have propagated")

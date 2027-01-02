"""Integration tests for the settings page (Step 18).

Covers ``settings_service`` and its three read endpoints, plus the page's
markup:
- App statistics (task/goal/recurring counts)
- External service configuration status (never reveals keys)
- Import history from the audit log, with what Undo / Restore needs

The page's other cards are tested with their own features: the Siri voice
token in test_voice_token_settings.py, Undo itself in test_recycle_bin.py,
the slot count in test_weekly_focus.py, the digest in test_digest*.py.

Key testing concepts:
- **Security** — API key values are never exposed, only boolean status
- **Statistics** — counts reflect actual DB state
- **Import history** — entries from ImportLog are returned newest first
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

import auth
from models import (
    Goal,
    GoalCategory,
    GoalPriority,
    ImportLog,
    RecurringFrequency,
    RecurringTask,
    Task,
    TaskStatus,
    TaskType,
    Tier,
    db,
)

# --- Access --------------------------------------------------------------------


@pytest.mark.parametrize("path", ["status", "stats", "imports"])
def test_api_needs_a_sign_in(client, monkeypatch, path):
    """Only the page's redirect was tested; the JSON behind it says what is
    configured and what was imported."""
    monkeypatch.setattr(auth, "get_current_user_email", lambda: None)
    assert client.get(f"/api/settings/{path}").status_code == 401


# --- Service status -----------------------------------------------------------


class TestServiceStatus:
    """Verify GET /api/settings/status returns config status."""

    def test_returns_only_booleans_for_the_known_services(self, authed_client):
        """The exact key set static/settings.js labels. Every value a bool is
        the real "never reveals a key" guard: a string can't slip in."""
        resp = authed_client.get("/api/settings/status")
        assert resp.status_code == 200
        body = resp.get_json()
        assert set(body) == {
            "google_oauth", "google_vision", "anthropic",
            "email", "digest_email", "digest_from",
        }
        assert all(isinstance(v, bool) for v in body.values())

    @pytest.mark.parametrize("missing", ["SMTP_USERNAME", "SMTP_PASSWORD"])
    def test_half_an_smtp_login_is_not_configured(
        self, authed_client, monkeypatch, missing,
    ):
        monkeypatch.delenv("BREVO_API_KEY", raising=False)
        monkeypatch.setenv("SMTP_USERNAME", "sender@gmail.com")
        monkeypatch.setenv("SMTP_PASSWORD", "fake-app-password")
        monkeypatch.delenv(missing)
        resp = authed_client.get("/api/settings/status")
        assert resp.get_json()["email"] is False

    def test_google_oauth_shows_configured(self, authed_client, monkeypatch):
        """OAuth is set in conftest, so should show True."""
        resp = authed_client.get("/api/settings/status")
        assert resp.get_json()["google_oauth"] is True

    def test_unconfigured_key_shows_false(self, authed_client, monkeypatch):
        monkeypatch.delenv("GOOGLE_VISION_API_KEY", raising=False)
        resp = authed_client.get("/api/settings/status")
        assert resp.get_json()["google_vision"] is False

    def test_smtp_login_counts_as_email(self, authed_client, monkeypatch):
        monkeypatch.delenv("BREVO_API_KEY", raising=False)
        monkeypatch.setenv("SMTP_USERNAME", "sender@gmail.com")
        monkeypatch.setenv("SMTP_PASSWORD", "fake-app-password")
        resp = authed_client.get("/api/settings/status")
        assert resp.get_json()["email"] is True

    def test_email_true_with_brevo_key_only(self, authed_client, monkeypatch):
        """The Brevo HTTP API path counts as a configured transport even
        with no SMTP creds (ADR-035)."""
        monkeypatch.delenv("SMTP_USERNAME", raising=False)
        monkeypatch.delenv("SMTP_PASSWORD", raising=False)
        monkeypatch.setenv("BREVO_API_KEY", "xkeysib-fake")
        resp = authed_client.get("/api/settings/status")
        assert resp.get_json()["email"] is True

    def test_never_reveals_key_values(self, authed_client, monkeypatch):
        monkeypatch.setenv("SMTP_PASSWORD", "super-secret-app-password")
        monkeypatch.setenv("BREVO_API_KEY", "xkeysib-super-secret-brevo-key")
        resp = authed_client.get("/api/settings/status")
        body_str = resp.get_data(as_text=True)
        assert "super-secret-app-password" not in body_str
        assert "xkeysib-super-secret-brevo-key" not in body_str

    def test_digest_email_shown_as_boolean(self, authed_client, monkeypatch):
        """digest_email returns True when set — never exposes the actual address."""
        monkeypatch.setenv("DIGEST_TO_EMAIL", "work@example.com")
        resp = authed_client.get("/api/settings/status")
        data = resp.get_json()
        assert data["digest_email"] is True
        # Verify the actual email address is not in the response
        assert "work@example.com" not in resp.get_data(as_text=True)

    def test_digest_email_false_when_not_set(self, authed_client, monkeypatch):
        monkeypatch.delenv("DIGEST_TO_EMAIL", raising=False)
        resp = authed_client.get("/api/settings/status")
        assert resp.get_json()["digest_email"] is False

    def test_digest_from_never_leaks_address(self, authed_client, monkeypatch):
        """digest_from returns True when set — never exposes the actual address."""
        monkeypatch.setenv("DIGEST_FROM_EMAIL", "noreply@example.com")
        resp = authed_client.get("/api/settings/status")
        data = resp.get_json()
        assert data["digest_from"] is True
        assert "noreply@example.com" not in resp.get_data(as_text=True)


# --- App statistics -----------------------------------------------------------


class TestAppStats:
    """Verify GET /api/settings/stats returns correct counts."""

    def test_empty_db_returns_zeros(self, authed_client):
        resp = authed_client.get("/api/settings/stats")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["total_tasks"] == 0
        assert body["active_tasks"] == 0
        assert body["total_goals"] == 0
        assert body["recurring_templates"] == 0

    def test_counts_active_tasks(self, authed_client, app):
        with app.app_context():
            db.session.add(Task(
                title="Active", type=TaskType.WORK, tier=Tier.INBOX,
            ))
            db.session.add(Task(
                title="Deleted", type=TaskType.WORK, tier=Tier.INBOX,
                status=TaskStatus.DELETED,
            ))
            db.session.commit()

        resp = authed_client.get("/api/settings/stats")
        body = resp.get_json()
        assert body["total_tasks"] == 2
        assert body["active_tasks"] == 1

    def test_counts_goals(self, authed_client, app):
        with app.app_context():
            db.session.add(Goal(
                title="Active goal",
                category=GoalCategory.WORK,
                priority=GoalPriority.SHOULD,
            ))
            db.session.add(Goal(
                title="Inactive goal",
                category=GoalCategory.WORK,
                priority=GoalPriority.SHOULD,
                is_active=False,
            ))
            db.session.commit()

        resp = authed_client.get("/api/settings/stats")
        assert resp.get_json()["total_goals"] == 1

    def test_counts_running_recurring_only(self, authed_client, app):
        """A paused template (#363) stays on /recurring but isn't counted."""
        with app.app_context():
            for title, active in (("Daily task", True), ("Paused", False)):
                db.session.add(RecurringTask(
                    title=title,
                    frequency=RecurringFrequency.DAILY,
                    type=TaskType.PERSONAL,
                    is_active=active,
                ))
            db.session.commit()

        resp = authed_client.get("/api/settings/stats")
        assert resp.get_json()["recurring_templates"] == 1


# --- Import history -----------------------------------------------------------


class TestImportHistory:
    """Verify GET /api/settings/imports returns audit log."""

    def test_empty_returns_empty_list(self, authed_client):
        resp = authed_client.get("/api/settings/imports")
        assert resp.status_code == 200
        assert resp.get_json() == []

    def test_returns_import_entries(self, authed_client, app):
        with app.app_context():
            db.session.add(ImportLog(
                source="onenote_test", task_count=5,
            ))
            db.session.add(ImportLog(
                source="excel_goals", task_count=3,
            ))
            db.session.commit()

        resp = authed_client.get("/api/settings/imports")
        body = resp.get_json()
        assert len(body) == 2

    def test_entries_have_expected_fields(self, authed_client, app):
        with app.app_context():
            db.session.add(ImportLog(
                source="test_source", task_count=10,
            ))
            db.session.commit()

        resp = authed_client.get("/api/settings/imports")
        entry = resp.get_json()[0]
        assert "id" in entry
        assert entry["source"] == "test_source"
        assert entry["task_count"] == 10
        assert "imported_at" in entry

    def test_says_what_undo_and_restore_need(self, authed_client, app):
        """batch_id + undone_at choose the row's button: none for a legacy
        import, Undo for a live one, "in the bin" for an undone one."""
        batch, undone = uuid.uuid4(), uuid.uuid4()
        with app.app_context():
            db.session.add_all([
                ImportLog(source="legacy", task_count=1),
                ImportLog(source="live", task_count=1, batch_id=batch),
                ImportLog(source="undone", task_count=1, batch_id=undone,
                          undone_at=datetime.now(UTC)),
            ])
            db.session.commit()

        rows = {r["source"]: r
                for r in authed_client.get("/api/settings/imports").get_json()}
        assert (rows["legacy"]["batch_id"], rows["legacy"]["undone_at"]) == (None, None)
        assert (rows["live"]["batch_id"], rows["live"]["undone_at"]) == (str(batch), None)
        assert rows["undone"]["batch_id"] == str(undone)
        assert datetime.fromisoformat(rows["undone"]["undone_at"])

    def test_keeps_the_newest_50(self, authed_client, app):
        now = datetime.now(UTC)
        with app.app_context():
            db.session.add_all([
                ImportLog(source=f"n{i}", task_count=1,
                          imported_at=now - timedelta(minutes=i))
                for i in range(51)
            ])
            db.session.commit()

        sources = [r["source"]
                   for r in authed_client.get("/api/settings/imports").get_json()]
        assert sources == [f"n{i}" for i in range(50)]

    def test_ordered_newest_first(self, authed_client, app):
        with app.app_context():
            old = ImportLog(source="old", task_count=1)
            old.imported_at = datetime.now(UTC) - timedelta(days=1)
            db.session.add(old)
            new = ImportLog(source="new", task_count=2)
            db.session.add(new)
            db.session.commit()

        resp = authed_client.get("/api/settings/imports")
        body = resp.get_json()
        assert body[0]["source"] == "new"
        assert body[1]["source"] == "old"


# --- Settings page HTML -------------------------------------------------------


class TestSettingsPageView:
    """Verify the /settings page renders with the expected structure."""

    def test_renders_200(self, client, monkeypatch):
        monkeypatch.setattr(auth, "get_current_user_email", lambda: "me@example.com")
        resp = client.get("/settings")
        assert resp.status_code == 200

    def test_has_stats_section(self, client, monkeypatch):
        monkeypatch.setattr(auth, "get_current_user_email", lambda: "me@example.com")
        html = client.get("/settings").data.decode()
        assert 'id="settingsStats"' in html
        assert 'id="statActiveTasks"' in html

    def test_has_services_section(self, client, monkeypatch):
        monkeypatch.setattr(auth, "get_current_user_email", lambda: "me@example.com")
        html = client.get("/settings").data.decode()
        assert 'id="settingsServices"' in html
        assert 'id="settingsServiceTable"' in html

    def test_has_digest_section(self, client, monkeypatch):
        monkeypatch.setattr(auth, "get_current_user_email", lambda: "me@example.com")
        html = client.get("/settings").data.decode()
        assert 'id="settingsDigest"' in html
        assert 'id="settingsDigestPreview"' in html
        assert 'id="settingsDigestSend"' in html

    def test_has_import_history_section(self, client, monkeypatch):
        monkeypatch.setattr(auth, "get_current_user_email", lambda: "me@example.com")
        html = client.get("/settings").data.decode()
        assert 'id="settingsImports"' in html
        assert 'id="settingsImportTable"' in html

    def test_has_the_cards_added_since(self, client, monkeypatch):
        """Focus slot count, Siri voice token (#499), the Recycle Bin count."""
        monkeypatch.setattr(auth, "get_current_user_email", lambda: "me@example.com")
        html = client.get("/settings").data.decode()
        assert 'id="settingsWeeklyFocusSlotCount"' in html
        assert 'id="settingsVoiceToken"' in html
        assert 'id="settingsBinCount"' in html

    def test_has_quick_links(self, client, monkeypatch):
        monkeypatch.setattr(auth, "get_current_user_email", lambda: "me@example.com")
        html = client.get("/settings").data.decode()
        assert 'id="settingsLinks"' in html
        # Inside the section: the nav links to some of these on every page.
        links = html[html.index('id="settingsLinks"'):].split("</section>")[0]
        for path in ("/review", "/scan", "/import", "/print"):
            assert f'href="{path}"' in links

    def test_loads_settings_js(self, client, monkeypatch):
        monkeypatch.setattr(auth, "get_current_user_email", lambda: "me@example.com")
        html = client.get("/settings").data.decode()
        assert "settings.js" in html

    def test_requires_auth(self, client, monkeypatch):
        monkeypatch.setattr(auth, "get_current_user_email", lambda: None)
        resp = client.get("/settings")
        assert resp.status_code == 302

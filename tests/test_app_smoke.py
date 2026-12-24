from __future__ import annotations

import time
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from acssls import config
from acssls.database import Database
from acssls.runtime import get_runtime

APP_FILE = str(Path(__file__).resolve().parents[1] / "app.py")


def _make_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[AppTest, Path]:
    db_file = tmp_path / "app_test.db"
    monkeypatch.setenv("ACSSLS_DB_PATH", str(db_file))
    monkeypatch.setenv("ACSSLS_DATA_DIR", str(tmp_path))
    at = AppTest.from_file(APP_FILE, default_timeout=90)
    at.run()
    assert not at.exception, at.exception
    return at, db_file


def _assert_page_clean(at: AppTest, page: str) -> None:
    at.radio(key="nav_page").set_value(page).run()
    assert not at.exception, f"{page} raised: {at.exception}"
    assert not at.error, f"{page} showed st.error: {[e.value for e in at.error]}"


class TestEmptyDatabase:
    def test_all_pages_render_on_empty_database(self, tmp_path, monkeypatch):
        at, db_file = _make_app(tmp_path, monkeypatch)
        assert len(at.exception) == 0
        # onboarding is shown and the app did not fabricate any surveys
        assert Database(db_file).list_surveys() == []
        for page in config.PAGES:
            _assert_page_clean(at, page)

    def test_home_generate_samples_button(self, tmp_path, monkeypatch):
        at, db_file = _make_app(tmp_path, monkeypatch)
        assert "home_generate_samples" in [b.key for b in at.button]
        at.button(key="home_generate_samples").click().run()
        assert not at.exception, at.exception
        db = Database(db_file)
        ids = {s["survey_id"] for s in db.list_surveys()}
        assert ids == {"ACSSLS-SIM-001", "ACSSLS-SIM-002"}
        # the generated surveys are clearly marked as simulated
        assert all(s["is_simulated"] == 1 for s in db.list_surveys())
        # after generation every page renders with real (simulated) data loaded
        for page in config.PAGES:
            _assert_page_clean(at, page)

    def test_sidebar_switches_active_survey(self, tmp_path, monkeypatch):
        at, db_file = _make_app(tmp_path, monkeypatch)
        at.button(key="home_generate_samples").click().run()
        assert not at.exception
        at.sidebar.selectbox(key="sidebar_survey_select").set_value("ACSSLS-SIM-001").run()
        assert not at.exception
        assert at.session_state["active_survey_id"] == "ACSSLS-SIM-001"


class TestSimulatedLiveFeedViaUi:
    def test_create_live_demo_survey_and_stream_simulated_packets(self, tmp_path, monkeypatch):
        at, db_file = _make_app(tmp_path, monkeypatch)
        runtime = get_runtime()
        live_id = None
        try:
            _assert_page_clean(at, "Survey Management")
            assert "mgmt_live_demo_survey" in [b.key for b in at.button]
            at.button(key="mgmt_live_demo_survey").click().run()
            assert not at.exception, at.exception
            db = Database(db_file)
            surveys = db.list_surveys()
            assert len(surveys) == 1
            live_id = surveys[0]["survey_id"]
            assert surveys[0]["is_simulated"] == 1
            assert surveys[0]["status"] == "running"
            assert at.session_state["active_survey_id"] == live_id

            _assert_page_clean(at, "Live Sensor Monitoring")
            at.button(key="live_start_sim").click().run()
            assert not at.exception, at.exception

            deadline = time.time() + 20.0
            while time.time() < deadline:
                if db.count_raw(live_id) >= 3:
                    break
                time.sleep(0.1)
            assert db.count_raw(live_id) >= 3, "simulated feed did not ingest packets in time"

            at.run()
            assert not at.exception, at.exception
            at.button(key="live_stop_sim").click().run()
            assert not at.exception, at.exception

            deadline = time.time() + 10.0
            while time.time() < deadline and runtime.simulation_status().get("running"):
                time.sleep(0.1)
            assert not runtime.simulation_status().get("running")

            raw = db.fetch_raw_df(live_id)
            assert len(raw) >= 3
            assert raw["is_simulated"].eq(1).all()
            assert db.fetch_processed_df(live_id)["is_simulated"].eq(1).all()
        finally:
            if runtime.simulation_status().get("running"):
                runtime.stop_simulation()
                deadline = time.time() + 5.0
                while time.time() < deadline and runtime.simulation_status().get("running"):
                    time.sleep(0.1)

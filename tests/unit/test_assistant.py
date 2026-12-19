"""WiFi Doctor Assistant: deterministic answers, grounding, citations and the local-only Ollama connector."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from tests.dashboard.conftest import MAC_RE, home, populated  # noqa: F401  (shared fixtures)
from wifi_doctor.assistant import ask, ollama
from wifi_doctor.assistant.deterministic import CITATION, answer, detect_intent
from wifi_doctor.assistant.facts import build_facts
from wifi_doctor.core.config import db_path
from wifi_doctor.core.models import utcnow
from wifi_doctor.core.prefs import load_prefs, save_prefs
from wifi_doctor.i18n import t
from wifi_doctor.reporting.analytics import ReportSpec, build_report_data
from wifi_doctor.storage import Database


def _sheet(lang: str = "en"):
    db = Database(db_path())
    try:
        ids = [r["id"] for r in db.list_runs() if r["modules"] != "wifi_privileged"]
        return build_facts(build_report_data(db, ReportSpec(run_ids=ids, lang=lang), generated_at=utcnow(), prefs=load_prefs()))
    finally:
        db.close()


@pytest.fixture
def sheet(populated):
    return _sheet()


EXAMPLES = {
    "Why is my download speed around 47 Mbps?": "speed",
    "Is my Wi-Fi the bottleneck?": "wifi_bottleneck",
    "What does an RSSI of -57 dBm mean?": "rssi",
    "Why is DNS slower through my router?": "dns_router",
    "Why do packets appear to be lost during downloads?": "loss",
    "Is this a confirmed problem or only a hypothesis?": "confirmed",
    "What should I test first?": "test_first",
    "Could changing DNS improve my download speed?": "dns_speed",
    "Should I buy another router?": "buy_router",
    "How do I verify that a change actually improved my connection?": "verify",
    # French and Arabic
    "Pourquoi mon débit de téléchargement est-il d'environ 47 Mbps ?": "speed",
    "Dois-je acheter un autre routeur ?": "buy_router",
    "Changer de DNS peut-il améliorer ma vitesse de téléchargement ?": "dns_speed",
    "لماذا تضيع الحزم أثناء التنزيل؟": "loss",
    "هل يجب أن أشتري راوتر جديد؟": "buy_router",
    "ماذا يعني مستوى إشارة RSSI ‎-57 dBm؟": "rssi",
}


@pytest.mark.parametrize("question,intent", EXAMPLES.items())
def test_intent_detection_in_three_languages(question, intent):
    assert detect_intent(question) == intent


def test_every_example_answer_cites_existing_facts_only(sheet):
    known = {f.id for f in sheet.facts}
    for i in range(1, 11):
        a = answer(t(f"as.example.{i}", "en"), sheet)
        md = a.markdown("en")
        cites = set(CITATION.findall(md))
        assert cites <= known, (i, cites - known)
        assert md.strip(), i


def test_answers_do_not_invent_a_plan_speed(sheet):
    md = answer("Why is my download speed around 47 Mbps?", sheet).markdown("en")
    assert t("as.unknown.plan", "en") in md
    assert "% of your subscribed" not in md


def test_user_provided_plan_is_used_and_labelled(populated):
    save_prefs(plan_down_mbps=50, plan_up_mbps=20)
    s = _sheet()
    plan = s.by_key("plan_down_mbps")
    assert plan.evidence == "USER-PROVIDED"
    md = answer("Why is my download speed around 47 Mbps?", s).markdown("en")
    assert "% of your subscribed" in md and f"[{plan.id}]" in md


def test_icmp_loss_is_never_presented_as_confirmed_application_loss(sheet):
    md = answer("Why do packets appear to be lost during downloads?", sheet).markdown("en")
    assert t("as.loss.icmp_only", "en") in md
    assert t("as.loss.unknown_app", "en") in md


def test_buying_a_router_is_not_recommended_without_evidence(sheet):
    md = answer("Should I buy another router?", sheet).markdown("en")
    assert t("as.buy.no_evidence", "en") in md and t("as.buy.avoid", "en") in md


def test_fact_sheet_has_no_private_data(populated):
    s = _sheet()
    blob = s.text() + s.to_json()
    assert not MAC_RE.search(blob)
    assert "Net2-5G" not in blob  # SSID
    assert "192.168.100.5" not in blob and "192.168.100.7" not in blob  # device addresses


@pytest.mark.parametrize("lang", ["fr", "ar"])
def test_answers_follow_the_language(populated, lang):
    s = _sheet(lang)
    md = answer(t("as.example.2", lang), s).markdown(lang)
    assert t("as.h.facts", lang) in md
    if lang == "ar":
        assert any("؀" <= c <= "ۿ" for c in md)


# --- Ollama connector -------------------------------------------------------------------------

def test_only_loopback_urls_are_accepted(monkeypatch):
    for url in ("http://127.0.0.1:11434", "http://localhost:11434", "http://[::1]:11434"):
        monkeypatch.setenv("WIFI_DOCTOR_OLLAMA_URL", url)
        assert ollama.base_url() == url
    for url in ("http://192.168.100.1:11434", "http://example.com:11434", "http://10.0.0.2"):
        monkeypatch.setenv("WIFI_DOCTOR_OLLAMA_URL", url)
        with pytest.raises(ollama.NotLocal):
            ollama.base_url()


def test_remote_url_falls_back_to_deterministic(populated, monkeypatch):
    monkeypatch.setenv("WIFI_DOCTOR_OLLAMA_URL", "http://example.com:11434")
    a = ask("Is my Wi-Fi the bottleneck?", _sheet(), backend="ollama")
    assert a.backend == "deterministic" and a.warning == t("as.llm.unavailable", "en")


def test_ollama_unavailable_falls_back(populated, monkeypatch):
    monkeypatch.setenv("WIFI_DOCTOR_OLLAMA_URL", "http://127.0.0.1:9")
    st = ollama.status(timeout=0.5)
    assert not st.running and not st.available
    a = ask("Is my Wi-Fi the bottleneck?", _sheet(), backend="auto")
    assert a.backend == "deterministic" and a.sections and not a.warning
    b = ask("Is my Wi-Fi the bottleneck?", _sheet(), backend="ollama")
    assert b.warning == t("as.llm.unavailable", "en")


def test_model_choice_never_picks_a_code_completion_model():
    assert ollama.pick_model(["qwen2.5-coder:7b", "qwen3.5:4b"]) == "qwen3.5:4b"
    assert ollama.pick_model(["qwen2.5-coder:7b", "phi4"]) == "phi4"
    assert ollama.pick_model(["qwen2.5-coder:7b", "phi4"], preferred="qwen2.5-coder:7b") == "qwen2.5-coder:7b"
    assert ollama.pick_model([]) is None


class _FakeOllama:
    """A tiny local HTTP server that mimics Ollama's /api/tags and /api/chat."""

    def __init__(self, reply: str, models=("qwen3.5:4b",)):
        self.reply, self.models, self.paths, self.bodies = reply, list(models), [], []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, obj):
                data = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                outer.paths.append(self.path)
                self._send({"models": [{"name": m} for m in outer.models]})

            def do_POST(self):
                outer.paths.append(self.path)
                outer.bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self._send({"message": {"role": "assistant", "content": outer.reply}})

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def fake_ollama(monkeypatch):
    servers = []

    def make(reply: str, **kw):
        s = _FakeOllama(reply, **kw)
        servers.append(s)
        monkeypatch.setenv("WIFI_DOCTOR_OLLAMA_URL", s.url)
        return s

    yield make
    for s in servers:
        s.close()


def test_ollama_answer_is_grounded_and_checked(populated, fake_ollama):
    s = _sheet()
    srv = fake_ollama("<think>scratch</think>Your sustained download is 47 Mbps [M1]; Wi-Fi is not the limit.")
    a = ask("Why is my download speed around 47 Mbps?", s, backend="ollama")
    assert a.backend == "ollama:qwen3.5:4b"
    assert "<think>" not in a.text and "[M1]" in a.text and not a.warning
    assert "/api/pull" not in srv.paths  # never downloads a model
    body = srv.bodies[-1]
    assert body["stream"] is False and "tools" not in body
    prompt = json.dumps(body, ensure_ascii=False)
    assert "[M1]" in prompt and not MAC_RE.search(prompt) and "Net2-5G" not in prompt
    assert "never present ping (ICMP) loss as confirmed" in body["messages"][0]["content"]


def test_ollama_answer_without_or_with_invented_citations_is_flagged(populated, fake_ollama):
    s = _sheet()
    fake_ollama("It is fine.")
    assert ask("Is my Wi-Fi the bottleneck?", s, backend="ollama").warning == t("as.llm.no_citation", "en")
    fake_ollama("See [M1] and [M999].")
    w = ask("Is my Wi-Fi the bottleneck?", s, backend="ollama").warning
    assert "M999" in w


def test_ollama_redirects_are_refused(populated, monkeypatch):
    class R(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", "http://example.com/api/tags")
            self.end_headers()

    srv = HTTPServer(("127.0.0.1", 0), R)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("WIFI_DOCTOR_OLLAMA_URL", f"http://127.0.0.1:{srv.server_port}")
        assert not ollama.status(timeout=2).running
    finally:
        srv.shutdown()
        srv.server_close()


def test_cli_ask_answers_from_stored_data_without_a_model(populated, capsys):
    from wifi_doctor import cli
    assert cli.main(["ask", "Why is my download speed around 47 Mbps?", "--lang", "en", "--backend", "ollama",
                     "--facts"]) == 0
    out = capsys.readouterr().out
    assert "[M" in out and "not available" in out  # the home fixture points Ollama at a closed port
    assert "no AI" in out
    assert cli.main(["ask", "Dois-je acheter un autre routeur ?"]) == 0  # French by default
    assert "routeur" in capsys.readouterr().out


def test_cli_ask_without_measurements(home, capsys):
    from wifi_doctor import cli
    assert cli.main(["ask", "Is my Wi-Fi the bottleneck?"]) == 1


def test_channel_questions_reach_the_wifi_answer():
    for q in ("Mon canal Wi-Fi est-il encombré ?", "Is my channel congested?", "هل القناة مزدحمة؟"):
        assert detect_intent(q) == "wifi_bottleneck"


def test_invented_figures_and_plan_claims_are_flagged(populated, fake_ollama):
    from wifi_doctor.assistant import ungrounded_figures
    assert ungrounded_figures("47 Mbps, 46.7 Mbps, -57 dBm", "46.7 Mbps and -57.2 dBm") == []
    assert ungrounded_figures("about 300 Mbps and 12 ms", "46.7 Mbps") == ["300 Mbps", "12 ms"]
    fake_ollama("The line delivers 999 Mbps [M1].")
    a = ask("Why is my download slow?", _sheet(), backend="ollama")
    assert a.text and "999 Mbps" in a.warning
    fake_ollama("Your subscription is 100 Mbps [M1].")
    assert t("as.llm.plan_claim", "en") in ask("Why is my download slow?", _sheet(), backend="ollama").warning
    save_prefs(plan_down_mbps=100.0)
    assert t("as.llm.plan_claim", "en") not in (ask("Why?", _sheet(), backend="ollama").warning or "")

import json
from datetime import date, timedelta
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import tracker  # noqa: E402


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBS_DB", str(tmp_path / "jobs.db"))


def run(capsys, *argv):
    assert tracker.main(list(argv)) == 0
    return json.loads(capsys.readouterr().out)


def test_normalization():
    assert tracker.norm_company("Acme, Inc.") == "acme"
    assert tracker.norm_company("Acme Corporation") == "acme"
    assert tracker.norm_title("Sr. Software Engineer (Remote)") == "senior software engineer"
    assert tracker.norm_title("Senior Software Engineer - Remote, US") == "senior software engineer"
    assert tracker.norm_title("Software Engineer II") == "software engineer 2"
    assert tracker.norm_key("Acme Inc", "Sr SWE") == tracker.norm_key("ACME", "Senior Software Engineer")


def test_canon_url():
    assert tracker.canon_url("https://Boards.Greenhouse.io/acme/jobs/123/?gh_src=linkedin") == \
        "https://boards.greenhouse.io/acme/jobs/123"


def test_canon_url_keeps_greenhouse_embed_identity():
    a = tracker.canon_url("https://job-boards.greenhouse.io/embed/job_app?for=databento&token=8076835&jr_id=abc")
    b = tracker.canon_url("https://job-boards.greenhouse.io/embed/job_app?for=ketch&token=4425423009&jr_id=xyz")
    assert a == "https://job-boards.greenhouse.io/embed/job_app?for=databento&token=8076835"
    assert a != b
    # tracking params and param order don't matter
    assert a == tracker.canon_url("https://job-boards.greenhouse.io/embed/job_app?token=8076835&for=databento&gh_src=x")
    # gh_jid identifies the job on employers' own careers pages too
    assert tracker.canon_url("https://careers.toasttab.com/jobs?gh_jid=8224111&jr_id=x") == \
        "https://careers.toasttab.com/jobs?gh_jid=8224111"
    # other hosts still drop the whole query string
    assert tracker.canon_url("https://example.com/job?id=1&utm_source=x") == "https://example.com/job"


def test_cross_board_duplicate(capsys):
    r = run(capsys, "add", "--source", "linkedin", "--job-id", "111", "--company", "Acme, Inc.",
            "--title", "Sr. Software Engineer", "--location", "Remote")
    assert r["added"]
    r = run(capsys, "check", "--source", "builtin", "--job-id", "999", "--company", "Acme",
            "--title", "Senior Software Engineer", "--location", "New York, NY")
    assert r["duplicate"] and r["match_reason"] == "same company + title"
    r = run(capsys, "add", "--source", "builtin", "--job-id", "999", "--company", "Acme",
            "--title", "Senior Software Engineer")
    assert not r["added"]


def test_same_source_id_duplicate(capsys):
    run(capsys, "add", "--source", "linkedin", "--job-id", "42", "--company", "A", "--title", "Engineer")
    r = run(capsys, "check", "--source", "linkedin", "--job-id", "42")
    assert r["duplicate"] and r["match_reason"] == "same source job id"


def test_apply_url_duplicate(capsys):
    run(capsys, "add", "--source", "jobright", "--company", "Foo", "--title", "Backend Engineer",
        "--apply-url", "https://jobs.lever.co/foo/abc?lever-source=jobright")
    r = run(capsys, "check", "--apply-url", "https://jobs.lever.co/foo/abc/")
    assert r["duplicate"] and r["match_reason"] == "same apply url"


def test_short_title():
    assert tracker.short_title("Senior Software Engineer") == "SE"
    assert tracker.short_title("Full-Stack Engineer") == "Full Stack"
    assert tracker.short_title("Sr. Frontend Developer") == "Frontend"
    assert tracker.short_title("Front End Engineer II") == "Frontend"
    assert tracker.short_title("Backend Engineer, Payments") == "Backend"


def test_site_label():
    assert tracker.site_label("linkedin", "https://linkedin.com/jobs/view/1", None) == "LinkedIn Easy Apply"
    assert tracker.site_label("glassdoor", "u", None) == "Glassdoor Easy Apply"
    assert tracker.site_label("builtin", "u", "https://boards.greenhouse.io/acme/jobs/1") == "Greenhouse"
    assert tracker.site_label("jobright", "u", "https://acme.wd5.myworkdayjobs.com/x") == "Workday"
    assert tracker.site_label("linkedin", "u", "https://careers.acme.com/1") == "Company Site"


def _job(**kw):
    base = dict(id=1, source="builtin", company="Acme", title="Software Engineer", location="Seattle, WA",
                url="https://builtin.com/job/1", apply_url="https://jobs.lever.co/acme/1",
                applied_at="2026-11-09 14:00:00", work_type="remote", is_contract=0,
                site_label=None, resume_file=None, sheet_row=None)
    base.update(kw)
    return base


def test_sheet_row_remote():
    r = tracker.build_sheet_row(_job())
    assert r["cells"]["A"] == "Acme (SE)"
    assert r["cells"]["B"] == "11/09/2026"
    assert r["cells"]["C"] == {"text": "Lever", "url": "https://jobs.lever.co/acme/1"}
    assert r["cells"]["D"] == ""
    assert r["cells"]["E"] == "No Response"
    assert r["copy_format_from"] == {"A": "H1", "E": "I5"}


def test_sheet_row_hybrid_onsite_contract():
    r = tracker.build_sheet_row(_job(work_type="hybrid", title="Full Stack Engineer"))
    assert r["cells"]["A"] == "Acme (Full Stack - Seattle, WA)"
    assert r["copy_format_from"]["A"] == "H2"
    assert tracker.build_sheet_row(_job(work_type="onsite"))["copy_format_from"]["A"] == "H3"
    assert tracker.build_sheet_row(_job(work_type="remote", is_contract=1))["copy_format_from"]["A"] == "H4"
    r = tracker.build_sheet_row(_job(work_type=None))
    assert r["copy_format_from"]["A"] is None and r["warnings"]


def test_contract_length():
    assert tracker.norm_contract_length("6 month contract") == "+6 months"
    assert tracker.norm_contract_length("12-month") == "+12 months"
    assert tracker.norm_contract_length("+3 months") == "+3 months"
    assert tracker.norm_contract_length("1 year") == "+1 year"
    assert tracker.norm_contract_length(None) is None

    remote = tracker.build_sheet_row(_job(is_contract=1, contract_length="+6 months"))
    assert remote["cells"]["A"] == "Acme (SE - +6 months)"
    assert remote["copy_format_from"]["A"] == "H4"
    hybrid = tracker.build_sheet_row(_job(work_type="hybrid", is_contract=1, contract_length="+12 months"))
    assert hybrid["cells"]["A"] == "Acme (SE - Seattle, WA - +12 months)"
    assert hybrid["copy_format_from"]["A"] == "H4"
    no_len = tracker.build_sheet_row(_job(work_type="onsite", is_contract=1))
    assert no_len["cells"]["A"] == "Acme (SE - Seattle, WA)"
    assert no_len["copy_format_from"]["A"] == "H4"


def test_contract_length_cli(capsys):
    a = run(capsys, "add", "--source", "builtin", "--job-id", "8", "--company", "Acme",
            "--title", "Software Engineer", "--work-type", "remote", "--contract-length", "6-month")
    run(capsys, "set-status", str(a["id"]), "applied")
    r = run(capsys, "sheet-row", str(a["id"]))
    assert r["cells"]["A"] == "Acme (SE - +6 months)" and r["copy_format_from"]["A"] == "H4"


def test_sheet_logging_flow(capsys):
    a = run(capsys, "add", "--source", "linkedin", "--job-id", "5", "--company", "Acme",
            "--title", "Frontend Engineer", "--location", "Austin, TX", "--work-type", "onsite")
    assert "error" in run(capsys, "sheet-row", str(a["id"]))  # not applied yet
    run(capsys, "set-status", str(a["id"]), "applied")
    r = run(capsys, "sheet-row", str(a["id"]))
    assert r["cells"]["A"] == "Acme (Frontend - Austin, TX)"
    assert r["cells"]["C"]["text"] == "LinkedIn Easy Apply"
    assert len(run(capsys, "unlogged")["rows"]) == 1
    run(capsys, "mark-logged", str(a["id"]), "--row", "1802")
    assert run(capsys, "unlogged")["rows"] == []


def test_count_today_and_report(capsys):
    a = run(capsys, "add", "--source", "linkedin", "--job-id", "1", "--company", "A", "--title", "SWE")
    run(capsys, "add", "--source", "linkedin", "--job-id", "2", "--company", "B", "--title", "SWE",
        "--status", "needs_review", "--reason", "borderline")
    assert run(capsys, "count-today")["applied_today"] == 0
    run(capsys, "set-status", str(a["id"]), "applied", "--reason", "Easy Apply")
    assert run(capsys, "count-today")["applied_today"] == 1
    rep = run(capsys, "report")
    assert rep["counts"]["applied"] == 1 and rep["counts"]["needs_review"] == 1
    assert rep["needs_attention"][0]["company"] == "B"


def test_months_before_clamps_day():
    from datetime import date
    assert tracker.months_before(date(2026, 11, 10), 6) == date(2026, 5, 10)
    assert tracker.months_before(date(2026, 8, 31), 6) == date(2026, 2, 28)


def test_reapply_allowed_after_six_months(capsys):
    run(capsys, "add", "--source", "glassdoor", "--job-id", "1", "--company", "Robinhood",
        "--title", "Full Stack Software Engineer", "--status", "applied", "--applied-on", "2025-10-17")
    r = run(capsys, "check", "--source", "linkedin", "--job-id", "77", "--company", "Robinhood",
            "--title", "Full Stack Software Engineer")
    assert not r["duplicate"]
    assert r["reapply_allowed_for"][0]["last_applied"] == "2025-10-17"


def test_recent_application_blocks(capsys):
    run(capsys, "add", "--source", "glassdoor", "--job-id", "2", "--company", "Superhuman",
        "--title", "Software Engineer, Full-Stack", "--status", "applied", "--applied-on", (date.today() - timedelta(days=30)).isoformat())
    r = run(capsys, "check", "--company", "Superhuman", "--title", "Software Engineer, Full-Stack")
    assert r["duplicate"] and r["match_reason"] == "same company + title"


def test_unapplied_record_blocks(capsys):
    run(capsys, "add", "--source", "linkedin", "--job-id", "3", "--company", "Coinbase",
        "--title", "Software Engineer", "--status", "needs_review")
    r = run(capsys, "check", "--company", "Coinbase", "--title", "Software Engineer")
    assert r["duplicate"]


def test_reapply_same_source_job_id_after_window(capsys):
    r = run(capsys, "add", "--source", "jobright", "--job-id", "abc", "--company", "Intuitive",
            "--title", "Full Stack Engineer", "--status", "applied", "--applied-on", "2026-01-14")
    assert r["added"]
    r = run(capsys, "check", "--source", "jobright", "--job-id", "abc", "--company", "Intuitive",
            "--title", "Full Stack Engineer")
    assert not r["duplicate"] and r["reapply_allowed_for"][0]["last_applied"] == "2026-01-14"
    r = run(capsys, "add", "--source", "jobright", "--job-id", "abc", "--company", "Intuitive",
            "--title", "Full Stack Engineer", "--status", "applied", "--applied-on", "2026-11-10")
    assert r["added"]
    # Both applications are kept, and the new one now blocks another re-apply.
    r = run(capsys, "check", "--source", "jobright", "--job-id", "abc")
    assert r["duplicate"] and r["existing"]["applied_at"][:10] == "2026-11-10"


def test_same_source_job_id_within_window_blocks(capsys):
    run(capsys, "add", "--source", "jobright", "--job-id", "abc", "--company", "Intuitive",
        "--title", "Full Stack Engineer", "--status", "applied", "--applied-on", "2026-09-01")
    r = run(capsys, "add", "--source", "jobright", "--job-id", "abc", "--company", "Intuitive",
            "--title", "Full Stack Engineer", "--status", "applied", "--applied-on", "2026-11-10")
    assert r["added"] is False and r["match_reason"] == "same source job id"


def test_connect_drops_legacy_unique_index():
    import sqlite3
    import db
    path = db.db_path()
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, "
                "source_job_id TEXT, url TEXT, apply_url TEXT, company TEXT NOT NULL, title TEXT NOT NULL, "
                "location TEXT, norm_key TEXT NOT NULL, match_score INTEGER, status TEXT NOT NULL DEFAULT 'seen', "
                "reason TEXT, first_seen TEXT NOT NULL DEFAULT (datetime('now', 'localtime')), applied_at TEXT)")
    old.execute("CREATE UNIQUE INDEX ux_jobs_source_id ON jobs(source, source_job_id) "
                "WHERE source_job_id IS NOT NULL")
    old.commit()
    old.close()
    conn = db.connect()
    names = {r["name"] for r in conn.execute("PRAGMA index_list(jobs)")}
    assert "ux_jobs_source_id" not in names and "ix_jobs_source_id" in names


def test_add_respects_reapply_window(capsys):
    run(capsys, "add", "--source", "linkedin", "--job-id", "4", "--company", "Acme",
        "--title", "Software Engineer", "--status", "applied", "--applied-on", "2026-09-01")
    r = run(capsys, "add", "--source", "linkedin", "--job-id", "5", "--company", "Acme",
            "--title", "Software Engineer", "--status", "applied", "--applied-on", "2026-11-01")
    assert r["added"] is False


def _applied(capsys, company="Acme", title="Software Engineer"):
    r = run(capsys, "add", "--source", "linkedin", "--company", company, "--title", title,
            "--status", "applied", "--applied-on", "2026-11-20", "--work-type", "remote")
    return r["id"]


def test_rejection_flow(capsys):
    jid = _applied(capsys)
    other = _applied(capsys, "Acme", "Data Engineer")
    m = run(capsys, "match-rejection", "--company", "Acme, Inc.", "--title", "Software Engineer (Remote)", "--thread", "t1")
    assert [j["id"] for j in m["exact"]] == [jid]
    assert [j["id"] for j in m["company_only"]] == [other]
    r = run(capsys, "mark-rejected", str(jid), "--on", "2026-11-30", "--thread", "t1")
    assert r["updated"] and r["job"]["status"] == "rejected" and r["job"]["rejected_at"] == "2026-11-30"
    # the same email is never processed twice, and rejected jobs are no longer candidates
    m = run(capsys, "match-rejection", "--company", "Acme", "--title", "Software Engineer", "--thread", "t1")
    assert m["already_processed"]
    m = run(capsys, "match-rejection", "--company", "Acme", "--title", "Software Engineer")
    assert m["exact"] == []
    # rejected jobs still block re-applying within 6 months
    c = run(capsys, "check", "--company", "Acme", "--title", "Software Engineer")
    assert c["duplicate"]
    # only applied jobs can be rejected
    assert not run(capsys, "mark-rejected", str(jid))["updated"]


def test_rejection_sheet_logging(capsys):
    jid = _applied(capsys)
    run(capsys, "mark-logged", str(jid), "--row", "50")
    run(capsys, "mark-rejected", str(jid), "--on", "2026-11-30")
    todo = run(capsys, "rejections-to-log")
    assert [r["sheet_row"] for r in todo["rows"]] == [50] and todo["set_column_E_to"] == "Rejected"
    assert run(capsys, "mark-rejection-logged", str(jid))["updated"]
    assert run(capsys, "rejections-to-log")["rows"] == []


def test_unlogged_rejected_job_gets_rejected_row(capsys):
    jid = _applied(capsys)
    run(capsys, "mark-rejected", str(jid), "--on", "2026-11-30")
    row = run(capsys, "sheet-row", str(jid))
    assert row["cells"]["E"] == "Rejected" and row["copy_format_from"]["E"] == "I4"
    assert [r["id"] for r in run(capsys, "unlogged")["rows"]] == [jid]


def test_match_rejection_company_name_variants(capsys):
    jid = _applied(capsys, "Gametime", "Full Stack Engineer")
    _applied(capsys, "Gametime", "Front End Engineer")
    _applied(capsys, "Game", "Full Stack Engineer")  # "game" is not a whole-word prefix match for gametime
    m = run(capsys, "match-rejection", "--company", "Gametime United", "--title", "Full Stack Engineer")
    assert [j["id"] for j in m["exact"]] == [jid]
    assert len(m["company_only"]) == 1


def test_email_thread_cache(capsys):
    jid = _applied(capsys)
    run(capsys, "mark-rejected", str(jid), "--on", "2026-11-30", "--thread", "rej1")
    r = run(capsys, "unreviewed", "--threads", "a:1,b:1,rej1:1")
    assert r["unreviewed"] == ["a", "b"] and r["already_reviewed"] == 1  # rejection threads count as reviewed
    assert run(capsys, "mark-reviewed", "--items", "a:1:confirmation,b:2:other")["updated"] == 2
    r = run(capsys, "unreviewed", "--threads", "a:1,b:2,c:1")
    assert r["unreviewed"] == ["c"]
    # a new message in an already-reviewed thread makes it reviewable again
    assert run(capsys, "unreviewed", "--threads", "a:2")["unreviewed"] == ["a"]
    assert "error" in run(capsys, "mark-reviewed", "--items", "a:1:bogus")

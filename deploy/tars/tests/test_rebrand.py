"""Renaming LiteLLM to TARS-LLM in the packaged Admin UI (rebrand.py)."""

from pathlib import Path

from rebrand import BRAND, STALE_TITLE, _rename, rebrand


def test_renames_text_a_person_reads():
    text = '<title>LiteLLM Dashboard</title>"Thanks for using LiteLLM!" `LiteLLM is a gateway` "Litellm Models"'
    renamed, count = _rename(text)
    assert renamed == (
        f'<title>{BRAND} Dashboard</title>"Thanks for using {BRAND}!" `{BRAND} is a gateway` "{BRAND} Models"'
    )
    assert count == 4


def test_drops_the_train_from_the_wordmark():
    assert _rename('children:"🚅 LiteLLM"') == (f'children:"{BRAND}"', 1)


def test_leaves_identifiers_and_table_names():
    text = '"LiteLLM_VerificationToken"===i,{a:1,LiteLLM:"bg-indigo-100"},t.LiteLLM,useLiteLLM()'
    assert _rename(text) == (text, 0)


def test_keeps_names_the_proxy_sends():
    text = '"LiteLLM Content Filter"===P()[e],t.LITELLM_PROXY="LiteLLM Gateway","LiteLLM Tool Permission Guardrail"'
    assert _rename(text) == (text, 0)


def test_renames_around_a_kept_name():
    renamed, count = _rename('"LiteLLM" "LiteLLM Gateway" "LiteLLM SDK"')
    assert renamed == f'"{BRAND}" "LiteLLM Gateway" "{BRAND} SDK"'
    assert count == 2


def test_rebrands_a_ui_directory_once(tmp_path: Path):
    (tmp_path / "index.html").write_text(STALE_TITLE, encoding="utf-8")
    (tmp_path / "chunk.js").write_text('a="LiteLLM Proxy"', encoding="utf-8")

    assert rebrand(tmp_path) == []
    assert (tmp_path / "index.html").read_text(encoding="utf-8") == f"<title>{BRAND} Dashboard</title>"
    assert (tmp_path / "chunk.js").read_text(encoding="utf-8") == f'a="{BRAND} Proxy"'
    assert (tmp_path / "favicon.ico").is_file()
    assert rebrand(tmp_path) == []


def test_fails_when_the_bundle_no_longer_matches(tmp_path: Path):
    (tmp_path / "index.html").write_text("<title>Gateway</title>", encoding="utf-8")
    assert rebrand(tmp_path) == ["renamed nothing: the UI bundle no longer has the text this script looks for"]


def test_fails_without_a_compiled_ui(tmp_path: Path):
    assert rebrand(tmp_path) == [f"no compiled Admin UI at {tmp_path}"]

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

def test_required_files_exist():
    for rel in [
        "README.md",
        "LICENSE",
        ".gitignore",
        "CHANGELOG.md",
        "pool_network_tester.py",
        "docs/pool_tester_guide.md",
    ]:
        assert (ROOT / rel).exists(), f"Missing: {rel}"

def test_gitignore_excludes_jsonl():
    content = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "*.jsonl" in content

def test_finish_and_footer_hardened():
    code = (ROOT / "pool_network_tester.py").read_text(encoding="utf-8")
    assert "WARN: failed to save result file:" in code
    assert "Gemini" in code

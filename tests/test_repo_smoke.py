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

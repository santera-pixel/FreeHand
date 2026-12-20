"""A skill's row in the first message keeps only the start of a long description; the full text stays on disk."""
from freehand import session

NL = chr(10)


def _skill(root, name, description):
    d = root / name
    d.mkdir(parents=True)
    text = NL.join(["---", "name: " + name, "description: " + description, "---", "# body", ""])
    (d / "SKILL.md").write_text(text, encoding="utf-8")


def test_skill_row_is_brief_and_full_description_stays_on_disk(tmp_path, isolated_home):
    long = " ".join(["Use when the task needs a long walkthrough of a very specific procedure"] * 6)
    _skill(isolated_home / "skills", "long-skill", long)

    block = session.context_block(tmp_path)

    row = next(line for line in block.splitlines() if line.startswith("- long-skill:"))
    about = row.split(": ", 1)[1].rsplit(" (", 1)[0]
    assert len(about) <= session.MAX_SKILL_ABOUT + 3      # cut at a word boundary, then "..."
    assert about.endswith("...")
    stored = next(s for s in session.skills(tmp_path) if s["name"] == "long-skill")
    assert stored["description"] == long                   # the SKILL.md still carries all of it

"""The specification holds no decision history, and each decision file names
its issue, its release, and the sections it changed (#248).

Two open pull requests conflict when each adds to the same column or the
same section, so each change records its decisions in a file of its own,
`docs/decisions/<issue>.md`. The files in `docs/decisions/before-248/` are
history, and nothing here reads them. Whether a pull request that needs a
file has one is left to the review.
"""

from pathlib import Path
import re
import unittest

from tests._support import PROJECT_ROOT, flat, section

SPEC = PROJECT_ROOT / "docs/magi-squad-spec.md"
DECISIONS = PROJECT_ROOT / "docs/decisions"
ADVICE = "decisions go to `docs/decisions/<issue>.md`"
CELL_BORDER = re.compile(r"(?<!\\)\|")
LINK = re.compile(r"\[([^\]]+)\]\(([^)]*)\)")
ISSUE = re.compile(
    r"https://github\.com/MagiLand/magi-squad/issues/[1-9][0-9]*")
VERSION = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")


def map_rows(spec: str) -> list[list[str]]:
    """The cells of each row of the table in section 2.1, the row of titles
    and the line below it included."""
    rows = []
    for line in section(spec, "\n### 2.1 ", "\n### 2.2 ").splitlines():
        cells = [cell.strip() for cell in CELL_BORDER.split(line.strip())]
        if len(cells) > 1:
            # The bars at the two ends of a row are optional in Markdown.
            rows.append(cells[not cells[0]:len(cells) - (not cells[-1])])
    return rows


def mapped_sections(spec: str) -> set[str]:
    """The names, such as `§2.1`, of the sections with a row in 2.1."""
    return {link[1] for row in map_rows(spec)
            if (link := LINK.fullmatch(row[0]))}


def history_faults(spec: str) -> list[str]:
    """Each place where the specification holds decision history again."""
    faults = [
        f"§2.1: the row of {row[0]} has {len(row)} cells, not 4; {ADVICE}"
        for row in map_rows(spec) if len(row) != 4]
    history = section(spec, "\n## 20. Decision History\n", "\n# Appendix A")
    for paragraph in re.split(r"\n[ \t]*\n", history):
        if paragraph.lstrip().startswith("**"):
            faults.append(f"§20: {flat(paragraph)[:60]!r} begins an entry; "
                          + ADVICE)
    return faults


def field_values(text: str, name: str) -> list[str]:
    """What each field of that name holds, up to the next list item or an
    empty line."""
    return [flat(value) for value in re.findall(
        rf"(?ms)^- \*\*{name}:\*\*(.*?)(?=^- |^[ \t]*$|\Z)", text)]


def file_faults(name: str, text: str, sections: set[str]) -> list[str]:
    """Each fault of a decision file, with the file's name."""
    faults = []
    values = {}
    for field in ("Issue", "Release", "Sections changed"):
        found = field_values(text, field)
        if len(found) == 1:
            values[field] = found[0]
        else:
            faults.append(f"{len(found) or 'no'} “{field}” field"
                          + ("s, not one" if found else ""))
    if "Issue" in values and not any(
            ISSUE.fullmatch(target)
            for _, target in LINK.findall(values["Issue"])):
        faults.append("“Issue” has no link to an issue of "
                      "https://github.com/MagiLand/magi-squad")
    if "Release" in values:
        faults.extend(
            f"“Release” has {version.strip()!r}, not a version of the form "
            "`v<major>.<minor>.<patch>`"
            for version in values["Release"].split(",")
            if not VERSION.fullmatch(version.strip()))
    if values.get("Sections changed") == "":
        faults.append("“Sections changed” names no section")
    elif "Sections changed" in values:
        for item in values["Sections changed"].split(","):
            link = LINK.fullmatch(item.strip())
            named = link[1] if link else item.strip()
            if named not in sections:
                faults.append(f"“Sections changed” names {named!r}, which "
                              "has no row in §2.1 of the specification")
    return [f"docs/decisions/{name}: {fault}" for fault in faults]


def decision_files() -> list[Path]:
    """Every file directly in `docs/decisions/`, but not one that the
    system hides there, such as `.DS_Store`."""
    return sorted(path for path in DECISIONS.iterdir()
                  if path.is_file() and not path.name.startswith("."))


class DecisionFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = SPEC.read_text(encoding="utf-8")
        self.sections = mapped_sections(self.spec)
        self.own = (DECISIONS / "248.md").read_text(encoding="utf-8")

    def assert_no_fault(self, faults: list[str]) -> None:
        if faults:
            self.fail("\n".join(faults))

    def line(self, name: str) -> str:
        """The line of a field in this change's own decision file."""
        return next(line for line in self.own.splitlines(keepends=True)
                    if line.startswith(f"- **{name}:**"))

    def changed(self, text: str, old: str, new: str) -> str:
        """The text with its one ``old`` replaced."""
        self.assertEqual(text.count(old), 1, old)
        return text.replace(old, new)

    def added_faults(self, old: str, new: str) -> list[str]:
        """The faults that a change to the specification adds, so that a
        fault it already has fails only the test that names it."""
        before = history_faults(self.spec)
        return [fault for fault in history_faults(
            self.changed(self.spec, old, new)) if fault not in before]

    def test_the_specification_holds_no_decision_history(self) -> None:
        self.assert_no_fault(history_faults(self.spec))

    def test_each_decision_file_names_issue_release_and_sections(
            self) -> None:
        for path in decision_files():
            with self.subTest(file=path.name):
                self.assert_no_fault(file_faults(
                    path.name, path.read_text(encoding="utf-8"),
                    self.sections))

    def test_history_in_the_specification_is_found(self) -> None:
        row = next(line for line in self.spec.splitlines()
                   if line.startswith("| [§1]("))
        entry = "**A new rule in v1.0.0.** The Developer decided it."
        heading = "\n## 20. Decision History\n"
        for case, old, new, start in (
            ("a fifth cell", row, row + " #1 |", "§2.1: the row of [§1]("),
            ("a fifth cell without a last bar", row, row + " #1",
             "§2.1: the row of [§1]("),
            ("a new row with five cells", row,
             f"{row}\n| [§99](#99-new) | — | — | — | #1 |",
             "§2.1: the row of [§99]("),
            ("a column title", "| v0.6.0 source |\n",
             "| v0.6.0 source | Amendments |\n",
             "§2.1: the row of Destination "),
            ("the last entry", "\n# Appendix A",
             f"\n{entry}\n\n# Appendix A", "§20: '**A new rule in v1.0.0.**"),
            ("the first entry", heading, f"{heading}\n{entry}\n",
             "§20: '**A new rule in v1.0.0.**"),
        ):
            with self.subTest(case=case):
                faults = self.added_faults(old, new)
                self.assertEqual(len(faults), 1, faults)
                self.assertTrue(faults[0].startswith(start), faults)
                self.assertTrue(faults[0].endswith(
                    "; decisions go to `docs/decisions/<issue>.md`"), faults)

    def test_other_changes_to_the_specification_are_accepted(self) -> None:
        row = next(line for line in self.spec.splitlines()
                   if line.startswith("| [§1]("))
        for case, old, new in (
            ("a row with four cells", row,
             f"{row}\n| [§99](#99-new) | — | — | — |"),
            ("a bar inside a cell", row,
             f"{row}\n| [§99](#99-new) | a \\| b | — | — |"),
            ("a paragraph without a bold title", "\n# Appendix A",
             "\nThis one has a **bold** word.\n\n# Appendix A"),
            ("a sentence in section 16.1", "\n### 16.1 Unit tests\n",
             "\n### 16.1 Unit tests\n\nThis sentence is new.\n"),
        ):
            with self.subTest(case=case):
                self.assert_no_fault(self.added_faults(old, new))

    def test_each_fault_of_a_decision_file_is_named(self) -> None:
        issue, release, changed = map(
            self.line, ("Issue", "Release", "Sections changed"))
        unknown = ("“Sections changed” names '§99', which has no row in §2.1 "
                   "of the specification")
        version = "not a version of the form `v<major>.<minor>.<patch>`"
        for case, old, new, fault in (
            ("no issue", issue, "", "no “Issue” field"),
            ("two issues", issue, issue * 2, "2 “Issue” fields, not one"),
            ("an issue without a link", issue, "- **Issue:** #248\n",
             "“Issue” has no link to an issue of "
             "https://github.com/MagiLand/magi-squad"),
            ("an issue of another repository", "/magi-squad/issues/248",
             "/another/issues/248",
             "“Issue” has no link to an issue of "
             "https://github.com/MagiLand/magi-squad"),
            ("no release", release, "", "no “Release” field"),
            ("an empty release", release, "- **Release:**\n",
             f"“Release” has '', {version}"),
            ("a release without v", release, "- **Release:** 1.0.0\n",
             f"“Release” has '1.0.0', {version}"),
            ("a release with more than a version", release,
             "- **Release:** v1.0.0-rc1\n",
             f"“Release” has 'v1.0.0-rc1', {version}"),
            ("a second release without v", release,
             "- **Release:** v1.0.0, 1.1.0\n",
             f"“Release” has '1.1.0', {version}"),
            ("no sections field", changed, "",
             "no “Sections changed” field"),
            ("no sections", changed, "- **Sections changed:**\n",
             "“Sections changed” names no section"),
            ("a section without a row", changed,
             changed.rstrip("\n") + ", [§99](../magi-squad-spec.md#99-no)\n",
             unknown),
            ("a section without a row or a link", changed,
             "- **Sections changed:** §1, §99\n", unknown),
            ("a section without a row on the next line", changed,
             changed.rstrip("\n") + ",\n  §99\n", unknown),
        ):
            with self.subTest(case=case):
                self.assertEqual(
                    file_faults("300.md", self.changed(self.own, old, new),
                                self.sections),
                    [f"docs/decisions/300.md: {fault}"])

    def test_another_release_is_accepted(self) -> None:
        release = self.line("Release")
        self.assert_no_fault(file_faults("248.md", self.changed(
            self.own, release, release.rstrip("\n") + ", v9.10.11\n"),
            self.sections))


if __name__ == "__main__":
    unittest.main()

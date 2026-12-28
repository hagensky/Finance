"""Die Hilfe muss zur Oberfläche passen: jede Seite erklärt, jedes Ziel vorhanden, jeder Knopf heißt noch so."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from finanzen import seed
from finanzen.services import first_steps
from finanzen.services.marks import TAX_TYPES

JS = Path(seed.__file__).parent / "static" / "js"
HELP = (JS / "help-texts.js").read_text("utf-8")
TOPICS = {m[1]: m[0] for m in re.finditer(r'\n  \{ id: "([a-z-]+)".*?(?=\n  \{ id: |\n\];)', HELP, re.S)}


def pages(name: str) -> list[str]:
    block = re.search(rf"const {name} = \[(.*?)\];\n", (JS / "app.js").read_text("utf-8"), re.S)[1]
    return re.findall(r'\["([a-z]*)", "', block)


def test_every_page_has_exactly_one_topic():
    menu = pages("PAGES") + pages("ADMIN") + pages("SUB_PAGES")
    assert "" in menu and "umsaetze" in menu and "pruefen" in menu and len(TOPICS) > 20
    explained = [page for text in TOPICS.values() for page in re.findall(r'"([a-z]*)"', re.search(r"pages: \[(.*?)\]", text)[1])]
    assert sorted(explained) == sorted(set(menu) - {"hilfe"})


@pytest.mark.parametrize("topic", TOPICS)
def test_targets_and_references_exist(topic):
    text, known = TOPICS[topic], {*pages("PAGES"), *pages("ADMIN"), *pages("SUB_PAGES")}
    targets = re.findall(r'\["([a-z]*)", "[^"]+"(?:, \{[^}]*\})?\]', re.search(r"\bto: \[(.*)\], see: \[", text)[1])
    assert targets and set(targets) <= known - {"depot", "kredit"}  # Diese beiden brauchen ein bestimmtes Konto.
    see = re.findall(r'"([a-z-]+)"', re.search(r"see: \[(.*?)\]", text)[1])
    assert see and set(see) <= TOPICS.keys() - {topic}
    assert re.search(r'group: "([^"]+)"', text)[1] in re.search(r"GROUPS = \[(.*?)\]", HELP)[1]


def test_labels_named_in_the_help_exist():
    interface = "\n".join(f.read_text("utf-8") for f in JS.rglob("*.js") if f.name != "help-texts.js" and "vendor" not in f.parts)
    names = {name for group in (seed.INCOME, seed.EXPENSE, seed.TRANSFER) for _, name, children in group for name in (name, *(c[1] for c in children))}
    names |= set(TAX_TYPES.values())
    labels = {label for text in TOPICS.values() for label in re.findall(r"\*([^*\n]+)\*", text)}
    assert len(labels) > 60
    assert sorted(label for label in labels if label not in names and label not in interface) == []
    assert all(text.count("*") % 2 == 0 for text in TOPICS.values())


def test_terms_are_explained_and_used():
    terms = set(re.findall(r"\n  ([a-z]+): \[", HELP.split("export const TERMS", 1)[1].split("export const FIRST_STEPS")[0]))
    used = {m for f in JS.rglob("*.js") for m in re.findall(r'(?:Term\} id=|term=(?:\$\{[^}"]*)?)"([a-z]+)"', f.read_text("utf-8"))}
    assert used == terms


def test_checklist_and_tour_lead_to_existing_pages_and_topics():
    known = {*pages("PAGES"), *pages("ADMIN"), *pages("SUB_PAGES")}
    steps = re.findall(r'\n  ([a-z]+): \["[^"]+", "[^"]+", "([a-z]*)", "([a-z-]+)"\]', HELP.split("export const FIRST_STEPS", 1)[1])
    assert [s[0] for s in steps] == list(first_steps.STEPS)
    tour = re.findall(r'\{ page: "([a-z]*)", target: "([a-z-]+)", topic: "([a-z-]+)"', (JS / "tour.js").read_text("utf-8"))
    assert len(tour) >= 8
    interface = "\n".join(f.read_text("utf-8") for f in (JS / "pages").glob("*.js"))
    for _, target, _ in tour:
        assert f'data-tour="{target}"' in interface or re.search(rf'data-tour=\$\{{[^}}]*"{target}"', interface), target
    assert {s[1] for s in steps} | {t[0] for t in tour} <= known
    assert {s[2] for s in steps} | {t[2] for t in tour} <= TOPICS.keys()


def test_no_command_line_and_nothing_real_in_the_help():
    assert not re.search(r"\buv run\b|Terminal|PowerShell|Kommandozeile", HELP)
    assert not re.search(r"\bDE\d\d[ \d]{10,}", HELP) and "http" not in HELP

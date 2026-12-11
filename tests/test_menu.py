"""Schema-generated menus (relatelens.menu) on the bundled NBA example graph."""
from pathlib import Path

import pytest

relate = pytest.importorskip("relate")
from relatelens import GraphContext, link  # noqa: E402
from relatelens.menu import Menu  # noqa: E402

NBA = Path(__file__).resolve().parents[1] / "examples" / "nba.rl"
pytestmark = pytest.mark.skipif(not NBA.exists(), reason="examples/nba.rl not present")


@pytest.fixture(scope="module")
def menu():
    return Menu(GraphContext.from_db(NBA))


def test_views_start_from_linked_entity(menu):
    ents = link("Which players were drafted by the Chicago Bulls?", menu.ctx).entities
    assert ("Chicago Bulls", "Team") in ents
    texts = [v.text for v in menu.views(ents)]
    assert "Player -draftedBy-> 'Chicago Bulls'" in texts


def test_compose_runs_read_only_and_grounding_drops_empty_views(menu):
    ents = [("Chicago Bulls", "Team")]
    db = relate.connect(str(NBA), read_only=True)
    views = menu.ground(db, menu.views(ents), ents)
    assert views and all(v.n != 0 for v in views)
    v = next(v for v in views if v.text == "Player -draftedBy-> 'Chicago Bulls'")
    assert v.preview.startswith(f"{v.n}")
    c = menu.compose(v, "count the Player (a number)", ents)
    assert db.classify(c.cypher, c.params).query_type == "r"
    n = list(db.execute(c.cypher, c.params).fetchall()[0].values())[0]
    assert n == v.n


def test_graph_wide_views_when_nothing_is_linked(menu):
    views = menu.views([])
    assert views and all(v.anchor_label is None for v in views)
    assert menu.forms(views[0], [])[0].startswith("the ")

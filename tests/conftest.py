"""A tiny Relate graph built fresh for each test session: no network, no LLM, no private data."""
from __future__ import annotations

import pytest
import relate

FIXTURE = """
CREATE (bulls:Team {name: 'Chicago Bulls', inception_year: 1966}),
       (knicks:Team {name: 'New York Knicks', inception_year: 1946}),
       (pg:Position {name: 'point guard'}), (sg:Position {name: 'shooting guard'}),
       (mj:Player {name: 'Michael Jordan', height_cm: 198.0, handedness: 'right'}),
       (sp:Player {name: 'Scottie Pippen', height_cm: 203.0, handedness: 'right'}),
       (mj1:Player {name: 'Mike James', height_cm: 185.0, handedness: 'right', description: 'basketball player (born 1975)'}),
       (mj2:Player {name: 'Mike James', height_cm: 188.0, handedness: 'left', description: 'basketball player (born 1990)'}),
       (mj)-[:playsFor {start_year: 1984}]->(bulls), (sp)-[:playsFor {start_year: 1987}]->(bulls),
       (mj1)-[:playsFor {start_year: 2003}]->(bulls), (mj2)-[:playsFor {start_year: 2017}]->(knicks),
       (mj)-[:playsPosition]->(sg), (sp)-[:playsPosition]->(sg),
       (mj1)-[:playsPosition]->(pg), (mj2)-[:playsPosition]->(pg),
       (splinter:Character {name: 'Splinter'}), (raph:Character {name: 'Raphael'}),
       (shredder:Character {name: 'Shredder'}),
       (splinter)-[:hasStudent]->(raph), (shredder)-[:killedBy]->(splinter)
"""


@pytest.fixture(scope="session")
def graph_path(tmp_path_factory) -> str:
    path = str(tmp_path_factory.mktemp("graph") / "fixture.rl")
    db = relate.connect(path)
    db.execute(FIXTURE)
    db.commit()
    db.close()
    return path


@pytest.fixture(scope="session")
def ctx(graph_path):
    from relatelens import GraphContext

    return GraphContext.from_db(graph_path)

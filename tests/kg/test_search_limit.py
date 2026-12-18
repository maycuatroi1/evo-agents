import random

import pytest

from tests.kg.built import sync_build
from tests.kg.hub_graph import hub_session
from tests.kg.test_store import commit, make_searchable, write

WORDS = "alpha beta gamma delta kiwi rollout outage search graph build node edge cache queue worker plan".split()
LIMITS = (1, 3, 5, 10, 25)


def crowded(tmp_path, kg_env):
    project = make_searchable(tmp_path, kg_env)
    app = tmp_path / "demo-app"
    rnd = random.Random(7)
    for i in range(80):
        body = " ".join(rnd.choice(WORDS) for _ in range(60))
        write(app / f"docs/n{i}.md", f"# Note {i} {rnd.choice(WORDS)}\n\n{body}\n")
        funcs = "\n".join(f"def {rnd.choice(WORDS)}_{rnd.choice(WORDS)}_{j}():\n    return 1\n" for j in range(4))
        write(app / f"app/m{i}.py", funcs)
    commit(app, "a crowded graph")
    return project


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_the_top_of_a_search_does_not_depend_on_its_limit(tmp_path, kg_env, seed):
    project = crowded(tmp_path, kg_env)
    sync_build(project)
    session = hub_session(project, "agent")
    rnd = random.Random(seed)
    for _ in range(25):
        query = " ".join(rnd.sample(WORDS, rnd.choice((1, 2, 3))))
        found = {
            limit: [
                n["id"]
                for n in session.call("kg_search", {"query": query, "limit": limit})["structuredContent"]["results"]
            ]
            for limit in LIMITS
        }
        for limit in LIMITS:
            assert found[limit] == found[25][:limit], (query, limit)

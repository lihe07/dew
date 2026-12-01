"""The agent's documentation: reading a topic or a section, searching, its links, and the examples it shows."""

import ast
import builtins
import re
from pathlib import Path

from stardew_agent import api, docs, sandbox_child
from stardew_agent.script import vet


def make(tmp_path):
    (tmp_path / "farming.md").write_text("# Farming\nTill, plant, and water.\n\n## water\nwater(area=None) waters thirsty crops.\nRaises NotEnough when the can is empty.\n\n## till\ntill(area) hoes bare ground.\n")
    (tmp_path / "fishing.md").write_text("# Fishing\nfish() and where to fish.\n\n## fish\nfish(casts=3) returns what was caught.\n")
    return tmp_path


def test_read_and_search_topics_and_sections(tmp_path):
    folder = make(tmp_path)
    assert docs.read("farming", folder).startswith("# Farming")
    assert docs.read("farming#water", folder) == "## water\nwater(area=None) waters thirsty crops.\nRaises NotEnough when the can is empty."
    assert "its sections are: water, till" in docs.read("farming#harvest", folder)
    assert "try: farming, fishing" in docs.read("mining", folder)
    assert docs.grep("notenough", folder) == "farming#water: Raises NotEnough when the can is empty."
    assert docs.grep("fish\\(", folder).startswith("fishing: fish() and where to fish.")
    assert docs.grep("[unclosed", folder) == "nothing matches '[unclosed'"  # not a valid regex: searched as text
    (folder / "farming").mkdir()  # topics form a tree by path
    (folder / "farming" / "crops.md").write_text("# Crops\nWhat grows when.\n\n## spring\nParsnips take 4 days.\n")
    assert list(docs.topics(folder)) == ["farming", "farming/crops", "fishing"]
    assert docs.read("farming/crops#spring", folder) == "## spring\nParsnips take 4 days."
    assert docs.grep("parsnips", folder) == "farming/crops#spring: Parsnips take 4 days."
    assert "try: farming, farming/crops" in docs.read("farming/soil", folder)


def test_every_link_and_example_in_the_docs_and_the_prompt_works():
    here = Path(docs.__file__).parent
    texts = {"prompts/agent.md": (here / "prompts" / "agent.md").read_text()} | {f"docs/{name}": path.read_text() for name, path in docs.topics().items()}
    broken = [f"{where} → {link}" for where, text in texts.items() for link in re.findall(r'docs\("([^"]+)"\)', text)
              if docs.read(link).startswith(("no topic", "no section"))]
    assert not broken, broken
    # the examples are Python using only the SDK
    examples = re.findall(r"Example:\n```\n(.*?)```", texts["prompts/agent.md"], re.S) + re.findall(r"```python\n(.*?)```", texts.get("docs/examples", ""), re.S)
    known = set(sandbox_child.namespace(sandbox_child.Channel(), api.spec())) | set(dir(builtins))
    assert len(examples) >= 1
    for source in examples:
        vet(source)
        tree = ast.parse(source)
        assigned = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
        assert used <= known | assigned, used - known - assigned

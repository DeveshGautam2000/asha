"""Finding the clinic's own answer to a general question.

Answers are read out exactly as written in faq/, never reworded by a model, so Asha can't make anything up.
In those files each "## question" is followed by other ways to ask it, then its answer. The search runs on this computer. Its model
(about 80 MB) is downloaded once, the first time it is needed.
"""

import hashlib
import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from threading import Lock

from agent.config import get_settings
from agent.logs import tool_call
from agent.windows_runtime import load_newer_runtime

FAQ_DIR = Path(__file__).resolve().parent.parent / "faq"
COLLECTION = "faq"
MIN_SCORE = 0.6  # 1 is identical, 0 is unrelated. Set so that unrelated questions go to staff.

loading = Lock()


@dataclass(frozen=True)
class Section:
    file: str
    questions: tuple[str, ...]  # different ways to ask it
    answer: str


@lru_cache
def sections() -> tuple[Section, ...]:
    found = []
    for path in sorted(FAQ_DIR.glob("*.md")):
        for part in path.read_text(encoding="utf-8").split("\n## ")[1:]:
            question, also, *answer = part.strip().split("\n")
            others = also.removeprefix("Also asked:").split(";")
            found.append(Section(path.name, (question, *(other.strip() for other in others)), " ".join(answer)))
    return tuple(found)


@lru_cache
def load_index():
    """Open the saved index, building it again if any answer has changed."""
    load_newer_runtime(get_settings().chroma_path / "runtime")
    import chromadb  # slow to load, so only when needed
    from chromadb.config import Settings

    client = chromadb.PersistentClient(str(get_settings().chroma_path), Settings(anonymized_telemetry=False))
    entries = [(number, asked) for number, section in enumerate(sections()) for asked in section.questions]
    version = hashlib.sha256(repr(sections()).encode()).hexdigest()
    if COLLECTION in [getattr(existing, "name", existing) for existing in client.list_collections()]:
        index = client.get_collection(COLLECTION)
        if (index.metadata or {}).get("version") == version and index.count() == len(entries):
            return index
        client.delete_collection(COLLECTION)
    index = client.create_collection(COLLECTION, metadata={"hnsw:space": "cosine", "version": version})
    index.add(
        ids=[str(position) for position in range(len(entries))],
        documents=[asked for _, asked in entries],
        metadatas=[{"section": number} for number, _ in entries],
    )
    return index


def nearest(question: str) -> tuple[Section, float]:
    """Return the closest section and how alike it is."""
    with loading:
        index = load_index()
    result = index.query(query_texts=[question], n_results=1)
    return sections()[result["metadatas"][0][0]["section"]], 1 - result["distances"][0][0]


def warm_up() -> None:
    """Load the search before anyone asks. A failure here is not fatal: search_faq handles it later."""
    try:
        nearest("Where do I park?")
    except Exception as error:
        logging.getLogger(__name__).warning("The FAQ search could not be loaded: %s", type(error).__name__)


def search_faq(question: str) -> str | None:
    """Return the clinic's answer, or None if nothing matches well."""
    with tool_call("search_faq") as call:
        try:
            section, score = nearest(question)
        except Exception:  # for example, no internet for the first download
            call.result = "Search unavailable"
            return None
        if score < MIN_SCORE:
            call.result = f"No good match ({score:.2f})"
            return None
        call.result = f"Found in {section.file} ({score:.2f})"
        return section.answer

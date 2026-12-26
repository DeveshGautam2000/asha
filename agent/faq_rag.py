"""Finding the clinic's own answer to a general question.

Answers are read out exactly as written in faq/ or on the Answers page, never reworded by a model, so Asha can't make anything up.
In the files each "## question" is followed by other ways to ask it, then its answer. The search runs on this computer. Its model
(about 80 MB) is downloaded once, the first time it is needed.
"""

import hashlib
import logging
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from threading import Lock

from agent.config import get_settings
from agent.logs import tool_call
from agent.windows_runtime import load_newer_runtime

FAQ_DIR = Path(__file__).resolve().parent.parent / "faq"
COLLECTION = "faq"
MIN_SCORE = 0.6  # 1 is identical, 0 is unrelated. Set so that unrelated questions go to staff.

# Staff write one wording of a question, not several, so ask for a closer match. "Do you give travel vaccines?" and
# "Do you do flu jabs?" score 0.6, and one must not get the other's answer.
CLOSE_SCORE = 0.65
STAFF = "staff answers"  # in place of a file name

loading = Lock()


@dataclass(frozen=True)
class Section:
    file: str
    questions: tuple[str, ...]  # different ways to ask it
    answer: str
    min_score: float = MIN_SCORE


@lru_cache
def file_sections() -> tuple[Section, ...]:
    found = []
    for path in sorted(FAQ_DIR.glob("*.md")):
        for part in path.read_text(encoding="utf-8").split("\n## ")[1:]:
            question, also, *answer = part.strip().split("\n")
            others = also.removeprefix("Also asked:").split(";")
            found.append(Section(path.name, (question, *(other.strip() for other in others)), " ".join(answer)))
    return tuple(found)


written: dict[str, str] = {}  # what staff wrote on the Answers page, by question


def use_answers(answers: dict[str, str]) -> None:
    """Use what staff have written from now on. It replaces a file's answer to the same question."""
    global written
    written = dict(answers)


def sections() -> tuple[Section, ...]:
    ours = dict(written)
    found = [replace(section, answer=ours.pop(section.questions[0], section.answer)) for section in file_sections()]
    return (*found, *(Section(STAFF, (question,), answer, CLOSE_SCORE) for question, answer in ours.items()))


# ---------- Searching ----------

@lru_cache
def load_index():
    """Open the saved index of the files, building it again if any of them has changed.

    What staff wrote isn't in it: practice conversations share this index, and they only use the files.
    """
    load_newer_runtime(get_settings().chroma_path / "runtime")
    import chromadb  # slow to load, so only when needed
    from chromadb.config import Settings

    client = chromadb.PersistentClient(str(get_settings().chroma_path), Settings(anonymized_telemetry=False))
    entries = [(number, asked) for number, section in enumerate(file_sections()) for asked in section.questions]
    version = hashlib.sha256(repr(file_sections()).encode()).hexdigest()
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


@lru_cache
def load_model():
    """Loaded once, because it takes about half a second."""
    from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2  # the one the index uses

    return ONNXMiniLM_L6_V2()


@lru_cache(maxsize=2000)
def meaning(text: str):
    """The numbers the search compares. For two texts, the sum of their products says how alike they are."""
    with loading:
        load_index()  # makes sure the search can run on this computer
        return load_model()([text])[0]


def likeness(first: str, second: str) -> float:
    """1 is identical, 0 is unrelated."""
    return float(meaning(first) @ meaning(second))


def nearest(question: str) -> tuple[Section, float]:
    """Return the closest section and how alike it is. One that is alike enough to use comes first."""
    found = sections()
    with loading:
        index = load_index()
    result = index.query(query_embeddings=[meaning(question)], n_results=1)
    matches = [(found[result["metadatas"][0][0]["section"]], 1 - result["distances"][0][0])]  # the files come first
    matches += [(section, likeness(question, section.questions[0])) for section in found if section.file == STAFF]
    return max(matches, key=lambda match: (match[1] >= match[0].min_score, match[1]))


def can_answer(question: str) -> bool:
    section, score = nearest(question)
    return score >= section.min_score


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
        if score < section.min_score:
            call.result = f"No good match ({score:.2f})"
            return None
        call.result = f"Found in {section.file} ({score:.2f})"
        return section.answer

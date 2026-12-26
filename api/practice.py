"""The Tests page: practice conversations, their last results, and running them again.

They run in a program of their own, with a made-up clinic in memory, so patients using Asha meanwhile notice nothing
and no real data is touched. For signed-in staff: api/staff.py guards these addresses.
"""

import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from threading import Lock, Thread, Timer
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, col, select

from agent.config import get_settings
from agent.logs import log
from agent.times import clock
from api import store
from api.desk import now
from api.store import TestResult, TestRun

ROOT = Path(__file__).resolve().parent.parent
RUNNER = [sys.executable, str(ROOT / "evals" / "run_evals.py"), "--lines"]
SHOWN_RUNS = 8
LONGEST_SECONDS = {False: 5 * 60, True: 20 * 60}  # by whether it uses the real AI
FAILED = "The last run stopped before it finished, so it isn't counted. Please try again."

Outcome = Literal["pass", "fail", "not run"]


# ---------- Running ----------

@dataclass
class Running:
    real_ai: bool
    process: subprocess.Popen
    started_at: datetime = field(default_factory=now)
    total: int = 0
    results: list[dict] = field(default_factory=list)


running: Running | None = None
problem: str | None = None  # with the last run
lock = Lock()


def start(real_ai: bool) -> None:
    """Start a run in the background. Raises 409 if there is one already."""
    global running, problem
    command = RUNNER if real_ai else [*RUNNER, "--offline"]
    with lock:
        if running:
            raise HTTPException(409, "They are already running.")
        try:
            process = subprocess.Popen(
                command, cwd=ROOT, env={**os.environ, "PYTHONUTF8": "1"}, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8",
            )
        except OSError as error:
            log.error("practice_not_started", error=type(error).__name__)
            raise HTTPException(500, "Sorry, they couldn't be started. Please try again.") from None
        running, problem = Running(real_ai, process), None
        Thread(target=follow, args=(running,), daemon=True).start()


def follow(run: Running) -> None:
    """Read each result as it comes, then save them all together."""
    global running, problem
    timer = Timer(LONGEST_SECONDS[run.real_ai], run.process.kill)
    timer.daemon = True
    timer.start()
    failed = None
    try:
        for line in run.process.stdout:
            read(run, line)
        code = run.process.wait()
        if code or not run.total or len(run.results) != run.total:
            log.error("practice_stopped", code=code, finished=len(run.results), total=run.total)
            failed = FAILED
        else:
            save(run)
    except (SQLAlchemyError, KeyError, OSError, ValueError) as error:
        log.error("practice_not_saved", error=type(error).__name__)
        failed = FAILED
    finally:
        timer.cancel()
        run.process.kill()  # does nothing if it has finished
        with lock:
            running, problem = None, failed


def read(run: Running, line: str) -> None:
    try:
        data = json.loads(line)
    except ValueError:
        return  # a library's message
    if not isinstance(data, dict):
        return
    if "total" in data:
        run.total = data["total"]
    elif "status" in data:
        run.results.append(data)


def save(run: Running) -> None:
    with Session(store.get_engine()) as session:
        passed = sum(result["status"] == "pass" for result in run.results)
        row = TestRun(started_at=run.started_at, finished_at=now(), real_ai=run.real_ai, passed=passed, total=run.total)
        session.add(row)
        session.flush()
        for result in run.results:
            session.add(TestResult(
                run_id=row.id, scenario=result["name"], should=result["should"],
                passed={"pass": True, "fail": False}.get(result["status"]),
                said=result["said"], expected=result["expected"], actual=result["actual"],
            ))
        session.commit()
    log.info("practice_finished", passed=passed, total=run.total, real_ai=run.real_ai)


def stop() -> None:
    """When the app closes, don't leave a run behind."""
    if run := running:
        run.process.kill()


# ---------- For staff ----------

class Row(BaseModel):
    name: str
    should: str
    runs: list[Outcome]  # newest last


class Failure(BaseModel):
    name: str
    times: str
    said: list[str]
    should: str
    expected: list[str]
    actual: list[str]


class Progress(BaseModel):
    done: int
    total: int
    real_ai: bool


class Tests(BaseModel):
    title: str
    status: str
    rows: list[Row]
    failure: Failure | None
    running: Progress | None
    problem: str | None
    can_use_ai: bool


class NewRun(BaseModel):
    real_ai: bool = False


def when(time: datetime) -> str:
    time, today = time.astimezone(), now().astimezone().date()
    days = {today: "today", today - timedelta(days=1): "yesterday"}
    day = days.get(time.date()) or f"on {time:%a} {time.day} {time:%b}"
    return f"{day} at {clock(time)} {time:%p}"


def capital(name: str) -> str:
    return name[:1].upper() + name[1:]


def outcome(result: TestResult) -> Outcome:
    return "not run" if result.passed is None else "pass" if result.passed else "fail"


def about(run: TestRun, results: list[TestResult]) -> str:
    text = f"Last run {when(run.finished_at)} with {'the real AI' if run.real_ai else 'prepared replies'}."
    if skipped := sum(result.passed is None for result in results):
        text += f" {skipped} couldn't run because the AI didn't answer."
    return text


def newest_failure(runs: list[list[TestResult]]) -> Failure | None:
    """The first one to fail in the most recent run that had a failure. The newest run comes first."""
    for position, results in enumerate(runs):
        for result in results:
            if result.passed is not False:
                continue
            history = [each for run in runs for each in run if each.scenario == result.scenario]
            failed = sum(each.passed is False for each in history)
            times = f"This failed in {failed} of the last {len(history)} runs." if len(history) > 1 else "This failed in the last run."
            if position and any(each.passed for run in runs[:position] for each in run if each.scenario == result.scenario):
                times += " It has passed since."
            return Failure(
                name=capital(result.scenario), times=times, said=result.said, should=result.should,
                expected=result.expected, actual=result.actual,
            )
    return None


def can_use_ai() -> bool:
    settings = get_settings()
    return bool(settings.llm_api_key and settings.llm_model)


router = APIRouter(prefix="/api/staff/tests")


@router.get("")
def tests() -> Tests:
    with lock:  # so that a run that has just finished is either running or saved
        progress = Progress(done=len(running.results), total=running.total, real_ai=running.real_ai) if running else None
        last_problem = problem
    with Session(store.get_engine()) as session:
        saved = session.exec(select(TestRun).order_by(col(TestRun.id).desc()).limit(SHOWN_RUNS)).all()
        found = session.exec(
            select(TestResult).where(col(TestResult.run_id).in_([run.id for run in saved])).order_by(col(TestResult.id))
        ).all()
    runs = [[result for result in found if result.run_id == run.id] for run in saved]
    if not saved:
        title, status = "No practice calls have been run yet", "They check that Asha still does the right thing."
    else:
        title, status = f"{saved[0].passed} of {saved[0].total} practice calls went right", about(saved[0], runs[0])
    return Tests(
        title=title, status=status, problem=last_problem, running=progress, can_use_ai=can_use_ai(),
        failure=newest_failure(runs),
        rows=[
            Row(name=capital(latest.scenario), should=latest.should, runs=[
                outcome(each) for run in reversed(runs) for each in run if each.scenario == latest.scenario
            ])
            for latest in (runs[0] if runs else [])
        ],
    )


@router.post("/run", status_code=202)
def run(new: NewRun) -> None:
    if new.real_ai and not can_use_ai():
        raise HTTPException(409, "The real AI needs an API key and a model in .env.")
    start(new.real_ai)

"""A user's question slots, shared by projects and by every interactive entry point.

Reserve before writing a conversation or starting a worker. A conditional book update
is the admission decision; counting questions without that write would race. Finished
jobs are removed on the next admission, including all parts of a split question.
"""

import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from application.questions.question_store import Question, QuestionChanged, QuestionRepository
from application.refusals import Refused

MAX_RUNNING_QUESTIONS = 2
# Longer than either intake Lambda can run. A reservation whose question was never
# written is held through a lost/late intake, then reclaimed without relying on TTL.
INTAKE_HOLD = timedelta(seconds=90)


class Slot(BaseModel):
    model_config = ConfigDict(frozen=True)

    project_id: str
    question_id: str
    reserved_at: datetime


class Book(BaseModel):
    revision: int = 0
    slots: list[Slot] = []


class BookStore(Protocol):
    def get(self, user: str) -> Book: ...
    def replace(self, user: str, previous: Book, slots: list[Slot]) -> bool:
        """Replace only the revision read; False means another intake wrote first."""


class InMemoryBookStore:
    def __init__(self) -> None:
        self._books: dict[str, Book] = {}
        self._lock = threading.Lock()

    def get(self, user: str) -> Book:
        with self._lock:
            return self._books.get(user, Book()).model_copy(deep=True)

    def replace(self, user: str, previous: Book, slots: list[Slot]) -> bool:
        with self._lock:
            current = self._books.get(user, Book())
            if current.revision != previous.revision:
                return False
            self._books[user] = Book(revision=current.revision + 1, slots=slots)
            return True

    def while_reserved(self, question: Question, write: Callable[[], None]) -> None:
        with self._lock:
            current = self._books.get(question.asked_by, Book())
            if not any(
                (slot.project_id, slot.question_id) == (question.project_id, question.id)
                for slot in current.slots
            ):
                raise Refused(429, "질문 접수 시간이 지나 자리가 반환되었습니다. 다시 요청하세요.")
            write()
            # Invalidate an intake that read this slot as missing before this write.
            # Checking membership alone would let that stale intake reclaim it later.
            self._books[question.asked_by] = current.model_copy(
                update={"revision": current.revision + 1}
            )


class QuestionAdmission:
    def __init__(
        self,
        questions: QuestionRepository,
        books: BookStore,
        *,
        maximum: int = MAX_RUNNING_QUESTIONS,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if maximum < 1:
            raise ValueError("At least one question slot is required.")
        # This is the raw store, not Overdue: reclaiming an expired question must win
        # its conditional write against a worker starting it at that very moment.
        self.questions = questions
        self.books = books
        self.maximum = maximum
        self.clock = clock

    def reserve(self, question: Question) -> None:
        if question.status != "running":
            return
        if question.parent_id:
            raise ValueError("A split part uses its original question's slot.")
        wanted = (question.project_id, question.id)
        for _ in range(8):
            now = self.clock()
            previous = self.books.get(question.asked_by)
            live = []
            for slot in previous.slots:
                running = self._live(slot.project_id, slot.question_id, now)
                if running is True or (running is None and now < slot.reserved_at + INTAKE_HOLD):
                    live.append(slot)
            if any((slot.project_id, slot.question_id) == wanted for slot in live):
                question._admitted = True
                return
            if len(live) >= self.maximum:
                self._full()
            live.append(
                Slot(project_id=question.project_id, question_id=question.id, reserved_at=now)
            )
            if self.books.replace(question.asked_by, previous, live):
                question._admitted = True
                return
        # Contention is a refusal, never an unchecked admission.
        self._full()

    def _full(self) -> None:
        raise Refused(
            429,
            f"동시에 실행할 수 있는 질문은 사용자당 {self.maximum}개입니다. "
            "진행 중인 질문과 분할 작업이 끝난 뒤 다시 요청하세요.",
        )

    def _live(self, project: str, question_id: str, now: datetime) -> bool | None:
        from application.analysis import deadlines

        for _ in range(3):
            found = self.questions.get(project, question_id)
            if found is None:
                return None
            if found.status == "split":
                # A part split again has its queries listed here in its place. Missing
                # parts of a stored split are held until their maximum waiting deadline,
                # not treated as finished.
                for child_id in found.parts:
                    running = self._live(project, child_id, now)
                    if running is True or (
                        running is None and now < found.asked_at + deadlines.PART_WAITING_DEADLINE
                    ):
                        return True
                return False
            if found.status != "running":
                return False
            settled = deadlines.question(found, now)
            if settled is found:
                return True
            try:
                self.questions.put(settled.at_rev(found.rev))
            except QuestionChanged:
                continue
            return False
        return True

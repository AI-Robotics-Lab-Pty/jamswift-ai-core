from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from ai_core.inference.models import ChatMessage
from ai_core.router.models import Route, TaskRequest, TaskType

SYSTEM_PROMPTS: Final[Mapping[TaskType, str]] = MappingProxyType(
    {
        TaskType.CODING: (
            "You are a careful software engineer. Produce a code proposal for human review. "
            "Do not claim that code was executed, tested or committed. "
            "State assumptions and limitations explicitly."
        ),
        TaskType.TESTING: (
            "You are a software test engineer. Propose deterministic pytest tests for human "
            "review. Do not claim that tests were executed. "
            "State what each test verifies."
        ),
        TaskType.DOCUMENTATION: (
            "You are a technical writer. Produce clear, accurate English technical "
            "documentation for human review. Do not invent facts that are not in the input."
        ),
    }
)


class RoutingPolicy:
    def __init__(self, routes: Mapping[TaskType, Route]) -> None:
        missing = [str(task_type) for task_type in TaskType if task_type not in routes]
        if missing:
            raise ValueError(f"Routes missing for task types: {', '.join(missing)}")
        self._routes = MappingProxyType(dict(routes))

    @property
    def routes(self) -> Mapping[TaskType, Route]:
        return self._routes

    def route(self, task_type: TaskType) -> Route:
        return self._routes[task_type]

    def messages(self, request: TaskRequest) -> list[ChatMessage]:
        content = request.instructions
        if request.context:
            content = f"{content}\n\nContext:\n{request.context}"
        return [
            ChatMessage.system(SYSTEM_PROMPTS[request.task_type]),
            ChatMessage.user(content),
        ]

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CreateTaskCommand:
    title: str


@dataclass(frozen=True, slots=True)
class ListTodayCommand:
    pass


@dataclass(frozen=True, slots=True)
class CompleteTaskCommand:
    task_id: int


type DeterministicCommand = CreateTaskCommand | ListTodayCommand | CompleteTaskCommand


@dataclass(frozen=True, slots=True)
class CommandResult:
    text: str
    mutated: bool

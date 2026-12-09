"""Terminal prompt helpers for the Lidl Plus CLI."""

import os
import select
import sys

class _InvalidChoice:
    pass


_INVALID_CHOICE = _InvalidChoice()


def _resolve_choice(answer: str, choices: list[str], display_choices: list[str]) -> str | _InvalidChoice:
    if answer.isdecimal() and 1 <= int(answer) <= len(choices):
        return choices[int(answer) - 1]
    if answer in choices:
        return answer
    if answer in display_choices:
        return choices[display_choices.index(answer)]
    return _INVALID_CHOICE


def _select_numbered_option(choices: list[str], display_choices: list[str]) -> str | None:
    selected: str | _InvalidChoice = _INVALID_CHOICE
    while selected is _INVALID_CHOICE:
        try:
            answer = input("Choice (number or name): ").strip()
        except EOFError:
            raise SystemExit(0) from None
        if answer.lower() in {"", "b", "back", "backspace"}:
            return None
        selected = _resolve_choice(answer, choices, display_choices)
        if selected is _INVALID_CHOICE:
            print("Invalid choice. Select a listed option.")
    if isinstance(selected, _InvalidChoice):
        raise RuntimeError("Choice selection ended without a valid option")
    return selected


def _select_terminal_option(
    prompt: str,
    choices: list[str],
    default: str | None,
    display_choices: list[str],
    message: str | None,
) -> str | None:
    import termios
    import tty

    selected = choices.index(default) if default in choices else 0
    input_fd = sys.stdin.fileno()
    previous_terminal = termios.tcgetattr(input_fd)
    confirmed = None
    try:
        tty.setcbreak(input_fd)
        while confirmed is None:
            sys.stdout.write("\x1b[2J\x1b[H")
            sys.stdout.write(f"{prompt}\n")
            for index, choice in enumerate(display_choices):
                marker = ">" if index == selected else " "
                sys.stdout.write(f" {marker} {index + 1}. {choice}\n")
            if message:
                sys.stdout.write(f"{message}\n")
            sys.stdout.write(
                "Use arrows to navigate, type a number to select, Enter to confirm, "
                "Backspace to go back, q to quit.\n"
            )
            sys.stdout.flush()

            key = os.read(input_fd, 1).decode("ascii")
            if key == "\x1b" and select.select([input_fd], [], [], 0.1)[0]:
                sequence = os.read(input_fd, 2).decode("ascii")
                if sequence == "[A":
                    selected = (selected - 1) % len(choices)
                elif sequence == "[B":
                    selected = (selected + 1) % len(choices)
            elif key in {"\r", "\n"}:
                confirmed = choices[selected]
            elif key.lower() == "q":
                raise SystemExit(0)
            elif key.isdecimal():
                number = key
                while (
                    1 <= int(number) <= len(choices)
                    and any(
                        str(choice_number).startswith(number)
                        for choice_number in range(int(number) + 1, len(choices) + 1)
                    )
                    and select.select([input_fd], [], [], 0.1)[0]
                ):
                    next_key = os.read(input_fd, 1).decode("ascii")
                    if not next_key.isdecimal():
                        break
                    number += next_key
                index = int(number)
                if 1 <= index <= len(choices):
                    confirmed = choices[index - 1]
            elif key in {"\x7f", "\b"}:
                return None
        return confirmed
    finally:
        termios.tcsetattr(input_fd, termios.TCSADRAIN, previous_terminal)


def select_option(
    prompt: str,
    choices: list[str],
    default: str | None = None,
    display_choices: list[str] | None = None,
    message: str | None = None,
) -> str | None:
    """Choose an option with arrow keys in a terminal or by number otherwise."""
    if not choices:
        raise ValueError("There are no options to select")
    display_choices = display_choices or choices
    if len(display_choices) != len(choices):
        raise ValueError("Display choices must match the selectable choices")

    if os.name == "nt" or not (sys.stdin.isatty() and sys.stdout.isatty()):
        print(prompt)
        for index, choice in enumerate(display_choices, start=1):
            print(f"  {index}. {choice}")
        if message:
            print(message)
        print("Enter backspace or 'back' to return.")
        return _select_numbered_option(choices, display_choices)

    return _select_terminal_option(prompt, choices, default, display_choices, message)

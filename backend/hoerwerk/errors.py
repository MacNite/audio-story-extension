"""Fehlerklassen mit verständlicher Meldung und konkreter Abhilfe."""

from __future__ import annotations


class UserFacingError(Exception):
    """Fehler, der so im Browser angezeigt werden darf (keine sensiblen Inhalte)."""

    def __init__(self, message: str, hint: str | None = None, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.status_code = status_code


class NotFound(UserFacingError):
    def __init__(self, what: str = "Eintrag") -> None:
        super().__init__(f"{what} nicht gefunden.", None, 404)


class Conflict(UserFacingError):
    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message, hint, 409)


class EngineUnavailable(UserFacingError):
    """Modell/Engine fehlt oder ist nicht erreichbar."""

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message, hint, 503)


class JobPaused(Exception):
    pass


class JobCancelled(Exception):
    pass


class JobSuperseded(Exception):
    """Der Versuch ist nicht mehr der aktuelle (Sperre verloren, neu eingeplant oder beendet)."""

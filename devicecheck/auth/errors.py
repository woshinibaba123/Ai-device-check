"""Stable exception identity across live reloads of automation and login_flow."""


class LoginBlocked(RuntimeError):
    pass


class LoginConfirmationTimeout(LoginBlocked):
    """Submission was attempted but no conclusive login result was observed."""

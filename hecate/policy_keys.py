"""The keys and options that supplied the settings a policy can take twice.

The packages and the external scope can each come from more than one place, so
the loader records which one applied. Reports use that to point at something
the user really wrote. Every other part of a policy has a single key, which
:mod:`hecate.policy_report` holds.
"""

from __future__ import annotations

import dataclasses as dc

_EXTERNAL_SCOPE = "tool.hecate.include_external_packages"


@dc.dataclass(frozen=True, slots=True)
class PolicyKeys:
    """Where the settings with several possible sources came from.

    Attributes
    ----------
    packages : str
        The TOML key or command-line option that declared the packages.
    external_scope : str
        The TOML key or command-line option that decided whether to check
        external packages.
    """

    packages: str = "tool.hecate.package"
    external_scope: str = _EXTERNAL_SCOPE


def external_scope_key(*, is_configured: bool, override: bool | None) -> str:
    """Return what decided whether to check external packages.

    Parameters
    ----------
    is_configured : bool
        Whether the configuration file sets the key.
    override : bool | None
        The value from the command line, or ``None`` without an option.

    Returns
    -------
    str
        The command-line option, or else the TOML key. The key is marked as a
        default when the file does not set it.
    """
    match override:
        case True:
            return "--include-external-packages"
        case False:
            return "--no-include-external-packages"
        case _:
            return _EXTERNAL_SCOPE if is_configured else f"{_EXTERNAL_SCOPE} (default)"

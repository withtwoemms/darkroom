"""The environment a subprocess darkroom starts is allowed to see.

Darkroom runs code it did not write, as the operator: the tenant's
capture hook, its ``serve`` command, its ``environment`` build, every
command an exposure names, and the agent CLIs. All of them are started
from the operator's own process, so without an explicit environment
they inherit the operator's whole shell -- the vault token included.

That inheritance is not an abstract exposure. ``darkroom.toml`` is a
builder-writable file, so a builder holding only Read, Write and Edit
reaches host execution with the operator's authority one iteration
later, and a rubric read made with the operator's own token is
indistinguishable from the operator's own read in an OpenBao audit
log. The vault's stated purpose -- that a builder cannot read the exam
-- does not survive a subprocess that carries the token.

So every launch of code the operator did not author passes
:func:`scrubbed_environment`. The scrub is deliberately a denylist of
*credentials darkroom itself issues*, not an allowlist: a tenant's
command legitimately needs PATH, HOME, and whatever its own app reads,
and an allowlist that guessed at those would break every project
rather than protect it. The ceiling is stated plainly in the vault
docs -- same-UID code can read the filesystem vault whatever the
environment says -- and this closes the part that is darkroom's to
close.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

#: Credentials darkroom hands its own processes and no subprocess needs.
#: The agent CLI's own credential is deliberately absent: the roles are
#: the operator's agents and authenticate as such -- the trust boundary
#: is the exam, not the model.
SCRUBBED_ENV = ("BAO_TOKEN", "VAULT_TOKEN")


def scrubbed_environment(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """``base`` (default the operator's own environment) without the
    credentials in :data:`SCRUBBED_ENV`."""
    source = os.environ if base is None else base
    return {k: v for k, v in source.items() if k not in SCRUBBED_ENV}

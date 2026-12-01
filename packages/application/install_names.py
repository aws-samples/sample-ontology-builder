"""The names of this install's own that the code makes at run time: the prefixes of the
Glue databases it creates (a CSV or file source's, a copied warehouse's) and the
CloudWatch namespace of its metrics (questions/emf.py).

One AWS account may hold several installs of Knoria, even in one region. An install with
an ID is told its names by its stack (packages/infra/stacks/install-names.ts, the same
KNORIA_* variables as here); the legacy install (no ID) keeps these defaults, the names it
always had. No install's grants or sweeps reach another's databases: an install's prefix
never begins another's, nor the legacy one's.

Apart from Settings: these are read where no other setting is (a database's name, a
metric line), and must not need the whole deployment's configuration to be valid.
"""

import re
from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class InstallNames(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="KNORIA_")
    csv_database_prefix: str = "knoria_"
    copy_database_prefix: str = "kcopy_"
    metric_namespace: str = "Knoria"

    @field_validator("csv_database_prefix", "copy_database_prefix")
    @classmethod
    def _database_prefix(cls, value: str) -> str:
        # A Glue (and Athena) database name: lowercase letters, digits and underscores.
        if not re.fullmatch(r"[a-z][a-z0-9]*_", value):
            raise ValueError(f"a Glue database prefix is lowercase, ending in _: {value!r}")
        return value

    @property
    def install_id(self) -> str:
        """The install's id, "" for the legacy install: its stack names its metrics'
        namespace Knoria/<id> (install-names.ts), read here rather than given again (the
        API's environment is at Lambda's 4 KB)."""
        found = re.fullmatch(r"Knoria/([a-z][a-z0-9]{1,11})", self.metric_namespace)
        return found.group(1) if found else ""


@lru_cache
def install_names() -> InstallNames:
    return InstallNames()

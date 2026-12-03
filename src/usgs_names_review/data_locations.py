"""Where downloaded reference data (GNIS state files, the Geolex cache) is stored.

The data is large and is fetched on first use, so it is kept outside the repository. Set the
environment variable ``USGS_NAMES_REVIEW_DATA`` to choose the folder; otherwise a folder in the
user's home directory is used.
"""

from __future__ import annotations

import os
import pathlib

DATA_ROOT_ENVIRONMENT_VARIABLE: str = "USGS_NAMES_REVIEW_DATA"
FALLBACK_DATA_ROOT: pathlib.Path = pathlib.Path.home() / ".usgs_names_review" / "data"


def resolve_data_root() -> pathlib.Path:
    """Return the folder that holds downloaded reference data.

    Returns:
        The folder named by ``USGS_NAMES_REVIEW_DATA`` if that variable is set and not empty,
        otherwise ``~/.usgs_names_review/data``. The folder is not created here.
    """
    configured_value = os.environ.get(DATA_ROOT_ENVIRONMENT_VARIABLE, "").strip()
    if configured_value:
        return pathlib.Path(configured_value)
    return FALLBACK_DATA_ROOT


DATA_ROOT: pathlib.Path = resolve_data_root()

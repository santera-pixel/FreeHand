"""Compatibility shim: model metadata lives at freehand.modelmetadata since the layout was flattened.

Add-ons written for the earlier layout import it as `freehand.runtime.modelmetadata`; re-export it here.
"""

from freehand.modelmetadata import *  # noqa: F401,F403
from freehand.modelmetadata import DEFAULT_EFFORTS  # noqa: F401

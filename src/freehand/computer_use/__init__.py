"""Computer use for FreeHand: an opt-in, host-side capability reached through bash.

The agent loop in ``freehand.runtime`` is not involved. The model runs ``freehand cua`` in bash; the CLI reads
and writes state under ``$FREEHAND_HOME/cua``, talks to the platform driver in this package, and attaches
screenshots through FreeHand's existing ``see`` path.
"""

"""Kept for compatibility: NCBI now runs on core's shared dispatch (#552).

``ncbi_weaver.BackendDispatchWeaver`` was NCBI's own copy, kept here until a second
weaver proved the abstraction; every source now uses core's.
"""

from braidworks.core import BackendDispatchWeaver

__all__ = ["BackendDispatchWeaver"]

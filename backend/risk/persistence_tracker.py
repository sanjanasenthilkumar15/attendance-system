"""
Persistence tracker (compatibility shim)
---------------------------------------
The rounded-coordinate groupby was replaced by real DBSCAN clustering in
risk/clustering.py. This module keeps the old import surface working.
"""
from risk.clustering import (  # noqa: F401
    PERSISTENCE_MIN_DAYS as PERSISTENCE_THRESHOLD_DAYS,
    assign_clusters,
    get_persistent_sources,
    track_persistence,
)

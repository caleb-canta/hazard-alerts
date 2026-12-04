"""hazard-alerts: early warning of natural hazards near Rwanda.

Reads the GDACS and USGS feeds, keeps events in Africa or within
1,500 km of Kigali, stores each event once (latest version), and emails
a map when something serious happens.
"""

__version__ = "1.0.0"

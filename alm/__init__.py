"""ALM, the Ambient Log Monitor (model ALM-1) by the Bureau of Applied Science.

This package must import nothing: the collector (alm.collector) is deployed with it on servers that have
only the standard library, and importing alm must not pull in the screen's dependencies (FastAPI, uvicorn,
Textual). See ARCHITECTURE.md for the module map.
"""

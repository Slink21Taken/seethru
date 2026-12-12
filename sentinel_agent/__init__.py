"""sentinel_agent -- the tool-using Sentinel agent (planner/executor loop, tools, validators, API).

Contract first: ``types`` and ``schemas`` are frozen (additive changes only) so the loop,
claim checker, Bench and the frontend trace can be built in parallel.
"""

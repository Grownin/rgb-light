"""No bundled optical observations. Local calibration stays in user-owned profile."""
def snapshot(state, room):
    return dict(status="unknown",basis="no_packaged_observation",strong_proof=False,
                automatic_activation=False,repeat_requested=False)

def advisory_research_pair(state, room, *, opt_in=False, route=None, wire_brightness=None, runs=None):
    # No user-specific pair is promoted without locally validated evidence.
    return None

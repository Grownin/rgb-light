"""Only explicitly validated original recovery recordings. No audio decoding.
Normal r1 wins; no search of arbitrary variants, no new renderer commands.
"""
from dataclasses import replace, is_dataclass
from pathlib import Path
from statistics import median
from math import isfinite
from instrument_lab import MAX_DECODED, read_json_file, file_digest
from instrument_cues_v2 import CuePlan
APPROVED={}  # No packaged personal recovery approvals.
RATE=44100
MARGIN_S=3.0

def bind_audio(root,song):
    rec=APPROVED.get(song.uid)
    if rec is None or song.name!=rec["name"]:raise ValueError("unapproved recovery")
    from supplemental_catalog_0215 import verify_bound_song
    verify_bound_song(root,song.uid,song.name)
    row=read_json_file(Path(root)/"catalog.json",MAX_DECODED).get(song.name)
    if type(row) is not dict or row.get("id")!=song.uid or row.get("path")!=rec["path"]:
        raise ValueError("recovered source catalogue identity changed")
    source=Path(rec["path"])
    if source.resolve(strict=True)!=source or source.suffix.lower()!=".mp3" or not source.is_file():
        raise ValueError("recovered source path changed")
    return replace(song,audio=source)

def resolve_recovery(root,song):
    rec=APPROVED.get(song.uid)
    if rec is None or song.name!=rec["name"]:return None
    song=bind_audio(root,song)
    home=Path(root).parent/"primary-analysis-v1"/rec["variant"]
    if home.resolve()!=home.absolute():raise ValueError("recovered analysis path is a symlink")
    return song,home/(song.uid+".json.z"),rec

def finite(v):return type(v) in (int,float) and isfinite(v)

def recovery_proof(body,rec):
    # SHA of complete candidate is checked before decompression. These
    # semantic checks forbid treating an unrelated variant as this proof.
    if body["uid"]!=rec["uid"] or body["track"]!=rec["name"] or body["variant"]!=rec["variant"]:
        raise ValueError("recovery identity")
    recovery=body["provenance"]["recovery"]
    transform=body["sources"]["mix"]["provenance"]["analysis_transform"]
    if (recovery["version"]!="alignment-recovery-v2" or recovery["original_uid"]!=rec["uid"]
        or recovery["algorithm"]!="channelwise DC center, no restoration to stems"
        or transform["kind"]!="per-channel-constant-dc-v1" or transform["channel_dc"]!=rec["means"]
        or body["identity"]["canonical_pcm_f32le_sha256"]!=rec["raw_canonical_sha256"]
        or transform["original_raw_canonical_sha256"]!=rec["raw_canonical_sha256"]
        or transform["centered_sha256"]!=rec["centered_sha256"]
        or body["sources"]["mix"]["pcm_f32le_sha256"]!=rec["centered_sha256"]
        or rec["centered_sha256"]==rec["raw_canonical_sha256"]):raise ValueError("recovery transform proof")
    p=recovery["proof"];n=body["timebase"]["frames"]
    if (not finite(p["full_corr"]) or not .90<=p["full_corr"]<=1
        or not finite(p["full_relative_rms"]) or not 0<=p["full_relative_rms"]<=.35):
        raise ValueError("recovery whole reconstruction")
    weak=[]
    for label,count in (("sampled",7),("holdout",8)):
        rows=p[label]
        if type(rows) is not list or len(rows)!=count:raise ValueError("recovery proof windows")
        active=[]
        for row in rows:
            a,b=row["start_sample"],row["length_samples"]
            if type(a) is not int or type(b) is not int or a<0 or b!=RATE or a+b>n:raise ValueError("recovery window clock")
            rms,ac=row["reference_rms"],row["centered_rms"]
            if not finite(rms) or not finite(ac) or not 0<=ac<=rms+1e-8:raise ValueError("recovery window energy")
            if row["status"]=="below-original-rms-floor":
                if rms>=.002 or ac>=.002:raise ValueError("active source cannot be excluded")
                weak.append((a/RATE,(a+b)/RATE));continue
            if row["status"]!="active" or rms<.002:raise ValueError("recovery window state")
            corr,lag,resid=row["zero_corr"],row["lag_ms"],row["relative_residual_rms"]
            if not all(finite(x) for x in (corr,lag,resid)) or not .38<=corr<=1 or abs(lag)>12 or resid<0:
                raise ValueError("recovery window alignment")
            active.append(corr)
            # Alignment at very quiet intervals can satisfy old thresholds
            # without supporting trustworthy instrument-specific overlays.
            if corr<.65 or resid>.35:weak.append((a/RATE,(a+b)/RATE))
        if len(active)<4 or sorted(active)[len(active)//2]<.65:raise ValueError("recovery alignment proof")
    return tuple(sorted(weak))

def restrict_plan(plan,weak):
    """Drop whole optional cues if their support/lookaround overlaps a weak
    recovered interval. Existing C and original mandatory rendering untouched."""
    if not weak:return plan
    def usable(a,b,lookback=0.,lookahead=0.):
        return all(b+lookahead<=x-MARGIN_S or a-lookback>=y+MARGIN_S for x,y in weak)
    if isinstance(plan,CuePlan):
        events=tuple(e for e in plan.events if usable(min(e.evidence_ms,e.start_ms)/1000,e.end_ms/1000,3.))
        return replace(plan,events=events,starts=tuple(e.start_ms for e in events))
    if is_dataclass(plan) and type(plan).__module__=="envelope_wave_012" and type(plan).__name__=="EnvelopePlan":
        return replace(plan,
            fades=tuple(e for e in plan.fades if usable(e.first,e.last,9.,5.)),
            pulses=tuple(e for e in plan.pulses if usable(min(e.onset,e.start),e.end,5.,2.)),
            calm=tuple((a,b) for a,b in plan.calm if usable(a,b,3.,3.)))
    if is_dataclass(plan) and type(plan).__module__=="arrangement_013" and type(plan).__name__=="Arrangement":
        def keep(seq):return tuple(e for e in seq if usable(min(e.evidence,e.start)-.16,e.end,5.,3.))
        return replace(plan,cuts=keep(plan.cuts),texture=keep(plan.texture),grooves=keep(plan.grooves))
    raise ValueError("unknown recovered plan type")

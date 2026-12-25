"""Offline primary evidence; never imported by the player or BLE sender.

All intervals use integer samples on the canonical 44.1-kHz recording clock.
Presence evidence from a supplied stem is not an instrument classifier.
"""
from base64 import b64decode, b64encode
from collections import Counter
from dataclasses import dataclass
import hashlib
import math
from statistics import median

SCHEMA = 1
EXTRACTOR = "primary-analysis-1.1"
LEGACY_EXTRACTORS = ("primary-analysis-1",)
RATE = 44100
HOP = 1764  # exact 40 ms
MAX_TRACK_S = 1200
MAX_SAMPLES = RATE*MAX_TRACK_S
NULL_I16 = -32768
SILENCE = -72.  # per-frame digital RMS gate, not an acoustic SPL
BANDS = (("low",20,250),("mid",250,2000),("high",2000,12000))
ROLES = ("vocals","bass","drums","other","guitar","electric_guitar","acoustic_guitar",
         "piano","keys","wind","strings","pitched_percussion","sitar","sound_effects")
GUITARS = ("guitar","electric_guitar","acoustic_guitar")
DRUMS = ("kick","snare","hat","tom","cymbal")
LEVEL_COLUMNS = (("rms_dbfs",10),("peak_dbfs",10),("relative_mix_db",10),
                 ("relative_track_q90_db",10),("relative_recent_db",10),
                 ("attack_db_per_s",1),("release_db_per_s",1))
STEREO_FIELDS = ("pan","width","correlation")
STEREO_SMOOTH = 10  # 400 ms of causal power context (including current)
PITCH_RATE, PITCH_FRAME, PITCH_HOP = 22050, 2048, 256
PITCH_BIN = 4410  # exact 100 ms
PITCH_MIN, PITCH_MAX = 65., 1000.
PITCH_COLUMNS = (("f0_hz",10),("model_voiced_probability",1000),("support_fraction",1000),
                 ("song_register",1000),("trend_semitones",100))
ACTIVITY_CODES = {"quiet":0,"weak":1,"active-like":2}
GUITAR_HOP = 4410
GUITAR_FFT = 8192
GUITAR_COLUMNS = (*((f"chroma_{i}",1000) for i in range(12)),("peak_tonality",1000),("centroid_hz",1))


def _integer(x,lo,hi):
    return type(x) is int and lo<=x<=hi


def _number(x,lo,hi):
    return type(x) in (int,float) and lo<=x<=hi and math.isfinite(x)


def _rowcount(n,hop):
    return (n+hop-1)//hop


def _scalar(x,digits=3):
    x=float(x)
    return round(x,digits) if math.isfinite(x) else None


def _db(power):
    import numpy as np
    power=np.asarray(power)
    with np.errstate(divide="ignore",invalid="ignore"):
        return np.where(power>0.,10*np.log10(power),np.nan)


def pack_table(data,columns,hop,samples):
    """Dense row-major int16 with exact clock and explicit unknown sentinel."""
    import numpy as np
    a=np.asarray(data)
    if a.shape!=(_rowcount(samples,hop),len(columns)):raise ValueError("table shape")
    scale=np.asarray([s for _,s in columns])
    dst=np.where(np.isfinite(a),np.rint(a*scale).clip(-32767,32767),NULL_I16).astype("<i2")
    return dict(codec="i16le",null=NULL_I16,start_sample=0,hop_samples=hop,rows=len(dst),
                columns=[list(c) for c in columns],data=b64encode(dst.tobytes()).decode("ascii"))


def validate_table(table,samples,columns,hop,*,floating=False):
    """Validate shape without loading DSP modules (suitable for read-only status)."""
    keys={"codec","start_sample","hop_samples","rows","columns","data"}
    if not floating:keys.add("null")
    size=4 if floating else 2
    rows=_rowcount(samples,hop)
    if (type(table) is not dict or set(table)!=keys
            or table["codec"]!=("f32le" if floating else "i16le")
            or (not floating and table["null"]!=NULL_I16)
            or type(table["start_sample"]) is not int or table["start_sample"]!=0
            or type(table["hop_samples"]) is not int or table["hop_samples"]!=hop
            or type(table["rows"]) is not int or table["rows"]!=rows
            or table["columns"] != [list(x) for x in columns]
            or not isinstance(table["data"],str)):
        raise ValueError("invalid table descriptor")
    length=rows*len(columns)*size
    if len(table["data"]) != 4*((length+2)//3):
        raise ValueError("invalid table size")
    # Fixed-size slices permit cooperative cancellation without weakening
    # base64 validation; padding is only accepted on the final slice.
    from verified_body_0216 import checkpoint
    encoded=table["data"];step=256*1024
    parts=[]
    for start in range(0,len(encoded),step):
        checkpoint()
        block=encoded[start:start+step]
        if start+step<len(encoded) and "=" in block:raise ValueError("invalid table padding")
        parts.append(b64decode(block,validate=True))
    raw=b"".join(parts)
    checkpoint()
    if len(raw)!=length:raise ValueError("invalid table payload")
    return raw


def unpack_table(table,samples,columns,hop):
    import numpy as np
    raw=validate_table(table,samples,columns,hop)
    a=np.frombuffer(raw,dtype="<i2").reshape(_rowcount(samples,hop),len(columns))
    return np.where(a==NULL_I16,np.nan,a/np.asarray([s for _,s in columns]))


def stereo_columns(full):
    prefixes=("wide",*(b[0] for b in BANDS)) if full else ("wide",)
    return tuple((p+"_"+f+suffix,1000) for suffix in ("","_causal400ms")
                 for p in prefixes for f in STEREO_FIELDS)


def _pcm(read,at,wanted):
    import numpy as np
    x=np.asarray(read(at,wanted),dtype="<f4")
    if x.shape!=(wanted,2) or not np.isfinite(x).all() or np.max(np.abs(x),initial=0.)>8.:
        raise ValueError("invalid or misaligned canonical stereo PCM")
    return x


def _window_power(frames):
    import numpy as np
    w=np.hanning(HOP)
    z=np.fft.rfft(frames*w[None,:,None],axis=1)
    # Parseval; compensate Hann energy, one-sided spectrum.
    f=np.fft.rfftfreq(HOP,1/RATE)
    weight=np.full(len(f),2./(HOP*np.sum(w*w)))
    weight[[0,-1]]/=2.
    el=np.abs(z[:,:,0])**2*weight
    er=np.abs(z[:,:,1])**2*weight
    cross=(z[:,:,0]*z[:,:,1].conj()).real*weight
    return np.stack([np.stack([x[:,(f>=a)&(f<b)].sum(axis=1) for x in (el,er,cross)],axis=1)
                     for _,a,b in BANDS],axis=1)


def _stereo(powers, active=None):
    import numpy as np
    l,r,x=powers.transpose(2,0,1)
    tot=l+r;valid=tot>=2*10**(SILENCE/10)
    if active is not None:valid &= active
    with np.errstate(divide="ignore",invalid="ignore"):
        pan=np.where(valid,(r-l)/tot,np.nan)
        width=np.where(valid,(tot-2*x)/(2*tot),np.nan)
        corr=np.where(valid & (l>=1e-12) & (r>=1e-12),x/np.sqrt(l*r),np.nan)
    return np.stack((pan.clip(-1,1),width.clip(0,1),corr.clip(-1,1)),axis=2)


def _trailing(a,n):
    import numpy as np
    s=np.concatenate((np.zeros_like(a[:1]),np.cumsum(a,axis=0,dtype=np.float64)),axis=0)
    j=np.arange(1,len(a)+1);i=np.maximum(j-n,0)
    return (s[j]-s[i])/(j-i).reshape((len(j),)+(1,)*(a.ndim-1))


def activity_spans(strong,weak,n):
    """Timestamp of onset/exit evidence and separate causal confirmation time."""
    result=[];run=0;off=0;start=None;confirmed=None
    for i,(on,sustain) in enumerate(zip(strong,weak)):
        if start is None:
            run=run+1 if on else 0
            if run>=5:  # 200 ms continuous strength before admitting an entry
                start=(i-4)*HOP;confirmed=min(n,(i+1)*HOP);off=0
        else:
            off=0 if sustain else off+1
            if off>=12:  # allow 480 ms release/short gaps; never backdate confirmation
                end=(i-11)*HOP
                if end>start:result.append(dict(start_sample=start,end_sample=end,
                    entry_confirmed_sample=confirmed,exit_confirmed_sample=min(n,(i+1)*HOP),eof=False))
                run=0;start=None
    if start is not None and n>start:
        result.append(dict(start_sample=start,end_sample=n,entry_confirmed_sample=confirmed,
                           exit_confirmed_sample=None,eof=True))
    return result


@dataclass(slots=True)
class Analysis:
    public: dict
    power: object  # 40-ms array; shared only within this explicit offline extraction


def analyze_source(read,n,*,role="mix",mix_power=None,full_stereo=None,batch_rows=96):
    """Chunked PCM analysis; read(start,count) supplies aligned stereo float samples."""
    import numpy as np
    if not _integer(n,1,MAX_SAMPLES) or role not in ("mix",*ROLES) or not _integer(batch_rows,1,256):
        raise ValueError("unsupported recording shape")
    full_stereo=(role=="mix" or role in ("vocals",*GUITARS)) if full_stereo is None else bool(full_stereo)
    nrows=_rowcount(n,HOP)
    p=np.empty((nrows,(1+len(BANDS)) if full_stereo else 1,3),dtype=np.float64)
    peak=np.empty(nrows,dtype=np.float64)
    counts=np.minimum(HOP,n-np.arange(nrows)*HOP)
    digest=hashlib.sha256(); clipping=0
    for left in range(0,nrows,batch_rows):
        right=min(nrows,left+batch_rows)
        start=left*HOP;end=min(n,right*HOP)
        pcm=_pcm(read,start,end-start)
        digest.update(pcm.tobytes(order="C"))
        clipping+=np.count_nonzero(np.abs(pcm)>=1.)
        if len(pcm)<(right-left)*HOP:
            pcm=np.pad(pcm,((0,(right-left)*HOP-len(pcm)),(0,0)))
        f=pcm.reshape(-1,HOP,2)
        L=f[:,:,0];R=f[:,:,1]
        local=counts[left:right]
        p[left:right,0,0]=np.sum(L*L,axis=1,dtype=np.float64)/local
        p[left:right,0,1]=np.sum(R*R,axis=1,dtype=np.float64)/local
        p[left:right,0,2]=np.sum(L*R,axis=1,dtype=np.float64)/local
        peak[left:right]=np.max(np.abs(f),axis=(1,2))
        if full_stereo:p[left:right,1:]=_window_power(f)
    power=np.mean(p[:,0,:2],axis=1)
    db=_db(power); peak_db=_db(peak**2)
    signals=db[np.isfinite(db) & (db>=SILENCE)]
    anchor=float(np.quantile(signals,.90)) if len(signals) else float("nan")
    floor=float(np.quantile(signals,.20)) if len(signals) else float("nan")
    if mix_power is None:
        mix_db=db.copy() if role=="mix" else np.full_like(db,np.nan)
    else:
        mix_power=np.asarray(mix_power)
        if (mix_power.shape!=power.shape or not np.isfinite(mix_power).all()
                or np.any(mix_power<0.)):raise ValueError("mix source not aligned")
        mix_db=_db(mix_power)
    mix_rel=db-mix_db
    recent=_db(_trailing(power[:,None],50)[:,0])
    derivative_base=np.where(np.isfinite(db),np.maximum(db,-90.),-90.)
    j=np.arange(len(db));old=np.maximum(0,j-3)
    change=(derivative_base-derivative_base[old])/np.maximum((j-old)*.04,.04)
    rise=np.maximum(0,change); fall=np.maximum(0,-change)
    still=(power==0.) & (np.nan_to_num(_trailing(power[:,None],4)[:,0])==0.)
    levels=np.stack((db,peak_db,mix_rel,db-anchor,db-recent,
                     np.where(still,np.nan,rise),np.where(still,np.nan,fall)),axis=1)
    level_gate=max(-56.,anchor-23.) if math.isfinite(anchor) else -56.
    weak_gate=max(SILENCE,anchor-35.) if math.isfinite(anchor) else SILENCE
    signal_ref=np.isfinite(mix_db)
    strong=(db>=level_gate) & (~signal_ref | (mix_rel>=-30.))
    weak=(db>=weak_gate) & (~signal_ref | (mix_rel>=-42.))
    acts=np.where(strong,2,np.where(weak,1,0))[:,None]
    spans=activity_spans(strong,weak,n)
    attacks=[];prior=-100
    for i in range(3,len(rise)):
        if i-prior>=4 and strong[i] and rise[i]>=36. and derivative_base[i]-derivative_base[i-3]>=4.5:
            # Amplitude attack only, not a confirmed hit/instrument subtype.
            attacks.append(min(n,(i+1)*HOP));prior=i
    dense=_trailing(np.isin(np.minimum(n,(np.arange(nrows)+1)*HOP),attacks).astype(np.float64)[:,None],25)
    density=dense[:,0]*np.minimum(np.arange(1,nrows+1),25)
    wide=_stereo(p)
    smooth=_stereo(_trailing(p,STEREO_SMOOTH),np.isfinite(wide[:,:,0]))
    stereo=np.concatenate((wide.reshape(len(wide),-1),smooth.reshape(len(smooth),-1)),axis=1)
    usable=np.isfinite(wide[:,0,0]); stable=usable & (wide[:,0,1]<=.001) & (np.abs(wide[:,0,0])<=.015) & (wide[:,0,2]>=.99)
    ratio=stable.sum()/usable.sum() if usable.any() else None
    stereo_kind="unknown" if usable.sum()<5 else "near-dual-mono" if ratio>=.98 else "stereo-variable"
    summary=dict(rms_dbfs=_scalar(_db(np.average(power,weights=counts))),
                 peak_dbfs=_scalar(_db(np.max(peak)**2)),active_rms_q90_dbfs=_scalar(anchor),
                 signal_floor_q20_dbfs=_scalar(floor),clipped_channel_samples=int(clipping),
                 observed_frames={k:int(np.count_nonzero(acts==v)) for k,v in ACTIVITY_CODES.items()},
                 stereo_kind=stereo_kind,dual_mono_fraction=_scalar(ratio) if ratio is not None else None,
                 observed_attack_candidates=len(attacks),presence_probability=None,true_snr_db=None)
    public=dict(role=role,pcm_f32le_sha256=digest.hexdigest(),summary=summary,
                dynamics=pack_table(levels,LEVEL_COLUMNS,HOP,n),
                stereo=pack_table(stereo,stereo_columns(full_stereo),HOP,n),full_stereo=full_stereo,
                activity=pack_table(np.column_stack((acts[:,0],density)),
                         (("signal_evidence",1),("amplitude_attacks_trailing_1s",1)),HOP,n),
                activity_spans=spans,amplitude_attacks_samples=attacks)
    return Analysis(public,power)


def _reliable_pitch(hz,voiced,prob,gate):
    """Suppress unsupported and isolated octave estimates; do not correct notes by guessing."""
    import numpy as np
    valid=gate & voiced & np.isfinite(hz) & np.isfinite(prob) & (prob>=.80) & (hz>=PITCH_MIN) & (hz<=PITCH_MAX)
    out=np.zeros(len(hz),dtype=bool)
    octave=0
    for i in np.flatnonzero(valid):
        ids=np.arange(max(0,i-3),min(len(hz),i+4))
        ids=ids[(ids!=i) & valid[ids]]
        if len(ids)<3:continue
        semis=12*np.log2(hz[i]/hz[ids])
        if np.count_nonzero(np.abs(semis)<=2.2)>=3:
            out[i]=True
        elif np.count_nonzero((np.abs(semis)>=10.5) & (np.abs(semis)<=13.5))>=3:
            octave+=1
    return out,octave


def analyze_pitch(read,n,vocal_power,mix_power,*,method=None):
    """Bounded pYIN on supplied vocals only; 100-ms diagnostics, not note labels.

    The injected method is for deterministic tests. Each pYIN chunk includes
    context but uses the same global hop lattice; no chunk timestamp drift.
    """
    import numpy as np
    from scipy.signal import resample_poly
    injected=method is not None
    if method is None:
        import librosa
        def method(x):
            return librosa.pyin(x,fmin=PITCH_MIN,fmax=PITCH_MAX,sr=PITCH_RATE,frame_length=PITCH_FRAME,
                               hop_length=PITCH_HOP,n_thresholds=40,resolution=.2,center=False)
    h=2*PITCH_HOP;win=2*PITCH_FRAME
    nframes=max(0,1+(n-win)//h)
    grid=np.arange(nframes,dtype=np.int64)
    center=grid*h+PITCH_FRAME
    hzs=np.full(nframes,np.nan); probs=np.full(nframes,np.nan); vf=np.zeros(nframes,dtype=bool)
    gate=np.zeros(nframes,dtype=bool)
    v=np.asarray(vocal_power);m=np.asarray(mix_power)
    if (v.shape!=(_rowcount(n,HOP),) or m.shape!=v.shape or not np.isfinite(v).all()
            or not np.isfinite(m).all() or np.any(v<0.) or np.any(m<0.)):
        raise ValueError("pitch references are not aligned")
    vdb=_db(v);positive=vdb[np.isfinite(vdb)]
    norm=float(np.quantile(positive,.90)) if len(positive) else -90.
    threshold=max(-58.,norm-25.)
    v_gate=(vdb>=threshold)&(m>=10**(SILENCE/10))&(v>=10**(-36./10)*m)
    for first in range(0,nframes,512):
        last=min(nframes,first+512)
        a=max(0,first-52);b=min(nframes,last+52)
        x=_pcm(read,a*h,(b-1-a)*h+win)
        rms=np.mean(np.square(x,dtype=np.float64),axis=0)
        mid=x.mean(axis=1)
        proportion=np.mean(np.square(mid,dtype=np.float64))/max(1e-15,float(rms.max()))
        if proportion<.18:continue  # destructive stereo cancellation or silence
        # Length is even and all chunk origins are on the global lattice.
        y=resample_poly(mid,1,2)
        hz,voiced,prob=map(np.asarray,method(y))
        if hz.shape!=(b-a,) or voiced.shape!=hz.shape or prob.shape!=hz.shape:
            raise ValueError("pitch backend returned unexpected frame clock")
        s=slice(first-a,last-a)
        hzs[first:last]=hz[s];probs[first:last]=prob[s]
        vf[first:last]=np.asarray(voiced[s],dtype=bool)
        # Reject local anti-phase/silence too, not just the chunk average.
        q=np.concatenate(([0.],np.cumsum(mid.astype(np.float64)**2)))
        starts=(np.arange(first,last)-a)*h
        mid_p=(q[starts+win]-q[starts])/win
        row=center[first:last]//HOP
        gate[first:last]=v_gate[row] & (mid_p>=np.maximum(10**(threshold/10)*.5,.15*v[row]))
    yes,octave=_reliable_pitch(hzs,vf,probs,gate)
    nb=_rowcount(n,PITCH_BIN)
    out=np.full((nb,len(PITCH_COLUMNS)),np.nan)
    for i in range(nb):
        a,b=np.searchsorted(center,(i*PITCH_BIN,(i+1)*PITCH_BIN))
        if b<=a:continue
        plausible=probs[a:b][np.isfinite(probs[a:b]) & (probs[a:b]>=0.) & (probs[a:b]<=1.)]
        accepted=hzs[a:b][yes[a:b]]
        share=len(accepted)/(b-a)
        out[i,1]=np.median(plausible) if len(plausible) else np.nan
        out[i,2]=share
        if len(accepted)>=3 and share>=.33:out[i,0]=np.median(accepted)
    valid_bins=np.flatnonzero(np.isfinite(out[:,0]))
    accepted=out[valid_bins,0]
    groups=np.split(valid_bins,np.where(np.diff(valid_bins)!=1)[0]+1)
    longest=max(map(len,groups),default=0)
    minimum=max(8,min(20,math.ceil(.02*nb)))
    supported=len(accepted)>=minimum and longest>=5
    stats=dict(status="supported" if supported else "sparse" if len(accepted) else "unknown",
               reliable_bins=len(accepted),total_bins=nb,longest_reliable_run_bins=longest,
               summary_min_bins=minimum,summary_min_contiguous_bins=5,
               median_hz=None,range_p10_p90_hz=None,median_voiced_probability=None,
               suppressed_isolated_octave_frames=octave,trend="unknown")
    if supported:
        lo,md,hi=np.quantile(accepted,(.10,.50,.90))
        stats.update(median_hz=round(float(md),2),range_p10_p90_hz=[round(float(lo),2),round(float(hi),2)])
        probs_for_hz=out[np.isfinite(out[:,0]),1]
        if np.isfinite(probs_for_hz).any():stats["median_voiced_probability"]=_scalar(np.nanmedian(probs_for_hz))
        if len(accepted)>=8 and 12*math.log2(hi/lo)>=1.5:
            out[:,3]=np.clip(np.log2(out[:,0]/lo)/math.log2(hi/lo),0,1)
    trends=[]
    for i in range(7,nb) if supported else ():
        seq=out[i-7:i+1,0]
        if np.isfinite(seq).sum()<7:continue
        first=seq[:4];last=seq[4:]
        delta=12*math.log2(float(np.nanmedian(last))/float(np.nanmedian(first)))
        # Do not synthesize a contour across missing entries or an apparent octave jump.
        if abs(delta)>10.:continue
        out[i,4]=delta
        trends.append("up" if delta>=.9 else "down" if delta<=-.9 else "stable")
    if len(trends)>=4:
        key,count=Counter(trends).most_common(1)[0]
        stats["trend"]=key if count/len(trends)>=.62 else "mixed"
    return dict(method="injected-diagnostic" if injected else "librosa.pyin",
                basis="separated vocals only; neither voice identity nor calibrated note probability",
                stats=stats,data=pack_table(out,PITCH_COLUMNS,PITCH_BIN,n),
                parameters=dict(rate=PITCH_RATE,frame_samples=PITCH_FRAME,hop_samples=PITCH_HOP,
                                min_hz=PITCH_MIN,max_hz=PITCH_MAX,min_voiced=.80))


def match_ticks(x,y,tol):
    """One-to-one max-count matching on sorted timestamps. Not ground truth."""
    i=j=0
    both=[];left=[];right=[]
    while i<len(x) and j<len(y):
        a,b=x[i],y[j]
        if abs(a-b)<=tol:both.append((a,b));i+=1;j+=1
        elif a<b:left.append(a);i+=1
        else:right.append(b);j+=1
    return both,left+list(x[i:]),right+list(y[j:])


def rhythm_diagnostics(m):
    sections=m["segments"]
    degenerate=[i for i,(a,b,_) in enumerate(sections) if b<=a]
    valid=[(a,b) for a,b,_ in sections if b>a]
    gap=[];overlap=[];prev=None
    for a,b in valid:
        if prev is not None and a-prev>1:gap.append([prev,a])
        if prev is not None and prev-a>1:overlap.append([a,min(prev,b)])
        prev=max(b,prev) if prev is not None else b
    per={}
    for cls in DRUMS:
        mix=m["mix"][cls];stem=m["drums"][cls]
        both,l,r=match_ticks(mix,stem,5)
        per[cls]=dict(mix_count=len(mix),drums_count=len(stem),agreed_count=len(both),
                       agreed_ticks=[list(pair) for pair in both],mix_only_ticks=l,drums_only_ticks=r,
                       median_offset_cs=median([b-a for a,b in both]) if both else None)
    duplicate=lambda x:len(x)-len(set(x))
    return dict(tick_rate=100,beat_source=m.get("beat_source","model"),
                section_source=m.get("section_source","model"),
                beats_ticks=list(m["beats"]),downbeats_ticks=list(m["downbeats"]),
                duplicate_beats=duplicate(m["beats"]),duplicate_downbeats=duplicate(m["downbeats"]),
                segments=[list(x) for x in sections],degenerate_sections=degenerate,
                gaps_ticks=gap,overlaps_ticks=overlap,percussion=per,raw_activations=None,
                agreement_basis="mix vs drum stem with same 5-class model; tolerance 50 ms, not accuracy",
                solo_basis="functional section label, not instrument identification")


def activation_table(manifest,uid,n):
    """Preserve explicitly supplied raw f32 100-Hz evidence; never infer old confidence."""
    import numpy as np
    if (type(manifest) is not dict or set(manifest)!={"schema","uid","streams"}
            or type(manifest["schema"]) is not int or manifest["schema"]!=1 or manifest["uid"]!=uid
            or type(manifest["streams"]) is not list or len(manifest["streams"])>2):
        raise ValueError("activation manifest identity")
    seen=set();out=[]
    cols=tuple((c,1) for c in DRUMS)
    ahop=RATE//100
    expected=_rowcount(n,ahop)
    for row in manifest["streams"]:
        if (type(row) is not dict or set(row)!={"source","rate","domain","labels","model","version",
                "weights_sha256","rows","missing_keys","unexpected_keys"} or row["source"] not in ("mix","drums")
                or row["source"] in seen or type(row["rate"]) is not int or row["rate"]!=100
                or row["labels"]!=list(DRUMS) or row["domain"] not in ("probability","logit")
                or type(row["rows"]) is not list or len(row["rows"])!=expected
                or any(type(row[k]) is not list or len(row[k])>256 or any(type(t) is not str or not 0<len(t)<=256
                   or not t.isprintable() for t in row[k]) for k in ("missing_keys","unexpected_keys"))
                or any(type(row[k]) is not str or not 0<len(row[k])<=128 or not row[k].isprintable()
                       for k in ("model","version"))
                or (row["weights_sha256"] is not None and not is_digest(row["weights_sha256"]))):
            raise ValueError("activation provenance or timing")
        seen.add(row["source"])
        a=np.asarray(row["rows"],dtype="<f4")
        limits=(0.,1.) if row["domain"]=="probability" else (-100.,100.)
        if a.shape!=(expected,len(DRUMS)) or not np.isfinite(a).all() or (a<limits[0]).any() or (a>limits[1]).any():
            raise ValueError("activation shape or domain")
        packed=dict(codec="f32le",start_sample=0,hop_samples=ahop,rows=expected,
                    columns=[list(x) for x in cols],data=b64encode(a.tobytes()).decode("ascii"))
        out.append({k:v for k,v in row.items() if k!="rows"}|{"table":packed})
    return out


def is_digest(x):
    return type(x) is str and len(x)==64 and all(c in "0123456789abcdef" for c in x)


def _scores(tp,fp,fn):
    return dict(precision=tp/(tp+fp) if tp+fp else None,recall=tp/(tp+fn) if tp+fn else None,
                f1=2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else None)


def score_presence(reference, observed):
    """Per aligned annotated sample: True/False/None. Abstentions are explicit."""
    if len(reference)!=len(observed) or any(v is not None and type(v) is not bool for v in [*reference,*observed]):
        raise ValueError("presence label pairs")
    counts=Counter((r,p) for r,p in zip(reference,observed) if r is not None)
    tp=counts[True,True];fp=counts[False,True];fn=counts[True,False]+counts[True,None]
    known=sum(counts.values()); unknown=counts[True,None]+counts[False,None]
    return dict(tp=tp,fp=fp,fn=fn,known=known,abstained=unknown,
                coverage=(known-unknown)/known if known else None)|_scores(tp,fp,fn)


def score_onsets(reference, observed, *, tolerance_ms=150):
    """Caller supplies only the independently annotated time scope/role."""
    if (not _integer(tolerance_ms,1,1000) or list(reference)!=sorted(set(reference))
            or list(observed)!=sorted(set(observed)) or not all(_integer(t,0,MAX_SAMPLES) for t in [*reference,*observed])):
        raise ValueError("onset annotations")
    both,fn,fp=match_ticks(reference,observed,round(RATE*tolerance_ms/1000))
    err=[abs(b-a)*1000/RATE for a,b in both]
    return dict(matches=len(both),missed=len(fn),false_positives=len(fp),
                median_abs_error_ms=median(err) if err else None)|_scores(len(both),len(fp),len(fn))


def score_f0(reference, observed):
    """Aligned Hz from listener/reference labels; None means unknown, not a wrong note."""
    if len(reference)!=len(observed) or any(x is not None and not _number(x,1,12000) for x in [*reference,*observed]):
        raise ValueError("F0 annotation pairs")
    errors=[abs(1200*math.log2(o/r)) for r,o in zip(reference,observed) if r is not None and o is not None]
    known=sum(r is not None for r in reference);within=sum(x<=50 for x in errors)
    return dict(known=known,measured=len(errors),within_50_cent=within,coverage=len(errors)/known if known else None,
                success_all_annotated=within/known if known else None,
                median_abs_error_cent=median(errors) if errors else None,
                octave_error_candidates=sum(1100<=e<=1300 for e in errors))


def guitar_phrases(table,guitar_db,mix_db,n):
    """Conservative temporal similarity; no assertion of notes, riffs, or solos."""
    import numpy as np
    c=np.asarray(table)[:,:12]
    valid=np.isfinite(c[:,0])
    buf=np.nan_to_num(c)
    norm=np.linalg.norm(buf,axis=1)
    unit=buf/np.maximum(1e-9,norm[:,None])
    width,step=16,4  # 1.6s at 100ms, time grid rather than assumed beat/meter
    usable={}
    for a in range(0,len(c)-width+1,step):
        v=valid[a:a+width]
        if v.sum()<13:continue
        u=unit[a:a+width]
        stable=buf[a:a+width][v]
        classes=stable.argmax(axis=1)
        # Disallow a sustained pedal/noise floor or one harmonic register.
        if len(set(classes))<3 or np.count_nonzero(classes[1:]!=classes[:-1])<2:continue
        if np.mean(np.sum(np.abs(stable[1:]-stable[:-1]),axis=1))<.10:continue
        usable[a]=(u,v)
    repeats=[];last=-100
    for a,(u,v) in usable.items():
        if a-last<width:continue
        candidates=[]
        for b in range(max(0,a-240),a-width+1,step):
            older=usable.get(b)
            if older is None:continue
            w,z=older
            both=v&z
            if both.sum()<13:continue
            score=float(np.mean((u*w).sum(axis=1)[both]))
            same=np.mean((u.argmax(axis=1)==w.argmax(axis=1))[both])
            if score>=.90 and same>=.75:candidates.append((score,same,b))
        if candidates:
            match,_,b=max(candidates)
            repeats.append(dict(kind="riff-like-recurrence",start_sample=a*GUITAR_HOP,
                end_sample=min(n,(a+width)*GUITAR_HOP),reference_start_sample=b*GUITAR_HOP,
                evidence_ready_sample=min(n,(a+width)*GUITAR_HOP),similarity=_scalar(match)))
            last=a
            if len(repeats)>=240:break
    # Upper-register, mix-prominent passage, not "lead guitar recognized".
    centroid=table[:,13]
    positive=centroid[np.isfinite(centroid)]
    upper=[];a=None
    if len(positive)>=16 and np.quantile(positive,.85)>=1.12*np.median(positive):
        edge=float(np.quantile(positive,.77))
        cond=valid & (centroid>=edge) & (np.max(buf,axis=1)>=.45)
        cond &= (np.asarray(guitar_db)>=-50.) & (np.asarray(guitar_db)-np.asarray(mix_db)>=-15.)
        for i,on in enumerate([*cond,False]):
            if on and a is None:a=i
            if not on and a is not None:
                if (i-a>=7 and len(set(buf[a:i].argmax(axis=1)))>=3 and
                        not any(r["start_sample"]<i*GUITAR_HOP and r["end_sample"]>a*GUITAR_HOP for r in repeats)):
                    upper.append(dict(kind="prominent-upper-register",start_sample=a*GUITAR_HOP,
                        end_sample=min(n,i*GUITAR_HOP),evidence_ready_sample=min(n,i*GUITAR_HOP)))
                a=None
    return repeats,upper[:240]


def guitar_signature(read,n,role,guitar_power,mix_power):
    """For explicitly supplied guitar estimates only, never from other."""
    import numpy as np
    if role not in GUITARS:raise ValueError("guitar descriptor needs an explicit guitar source")
    rows=_rowcount(n,GUITAR_HOP)
    data=np.full((rows,len(GUITAR_COLUMNS)),np.nan)
    ends=np.minimum(n,(np.arange(rows)+1)*GUITAR_HOP)
    idx=(ends-1)//HOP
    gp=_db(np.asarray(guitar_power)[idx]);mp=_db(np.asarray(mix_power)[idx])
    f=np.fft.rfftfreq(GUITAR_FFT,1/RATE)
    bands=np.flatnonzero((f>=75)&(f<=3200))
    semis=69+12*np.log2(f[bands]/440)
    note=np.rint(semis).astype(int)%12
    pitch_distance=np.abs(semis-np.rint(semis))
    w=np.hanning(GUITAR_FFT)
    for first in range(0,rows,48):
        last=min(rows,first+48)
        active=np.arange(first,last)
        active=active[(ends[active]>=GUITAR_FFT)&(gp[active]>=-55.)&(gp[active]-mp[active]>=-34.)]
        if not len(active):continue
        a=int(ends[active[0]]-GUITAR_FFT);b=int(ends[active[-1]])
        x=_pcm(read,a,b-a)
        z=np.lib.stride_tricks.sliding_window_view(x,GUITAR_FFT,axis=0)
        frames=z[ends[active]-GUITAR_FFT-a]*w
        p=np.sum(np.abs(np.fft.rfft(frames,axis=-1))**2,axis=1)
        peak=(p[:,bands]>p[:,bands-1]) & (p[:,bands]>=p[:,bands+1])
        candidates=p[:,bands]*peak
        total=p[:,bands].sum(axis=1);pt=candidates.sum(axis=1)/np.maximum(1e-15,total)
        chroma=np.stack([np.sum(candidates[:,note==i]*(1-pitch_distance[note==i]),axis=1) for i in range(12)],axis=1)
        magnitude=chroma.sum(axis=1)
        keep=(magnitude>0.) & (pt>=.32)
        centroid=np.sum(p[:,bands]*f[bands],axis=1)/np.maximum(1e-15,total)
        data[active[keep],:12]=chroma[keep]/magnitude[keep,None]
        data[active[keep],12]=pt[keep]
        data[active[keep],13]=centroid[keep]
    repeats,upper=guitar_phrases(data,gp,mp,n)
    return dict(status="spectral-evidence" if np.isfinite(data[:,0]).any() else "unknown",
        basis="harmonic peak chroma on explicit guitar stem; repetition and register clues, not notes or solos",
        data=pack_table(data,GUITAR_COLUMNS,GUITAR_HOP,n),recurrence=repeats,upper_register=upper)

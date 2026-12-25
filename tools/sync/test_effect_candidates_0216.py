"""CPU-only deterministic fixtures. No files/audio/device or app started."""
from dataclasses import replace
from itertools import groupby
import unittest
from effect_candidates_0216 import (ALL_IDS,DEFAULT_ENABLED,ROOM,Level,Window,ActivitySpan,Repeat,Section,Evidence,
                                    Permit,candidate_plan,compile_effect,ROLES)
from arrangement_013 import Cue
from envelope_wave_012 import QuietFade,BassPulse
from instrument_cues_v2 import CueEvent

UID="a"*64+"-960000"
TRACK="fixture"
A="#010102"; B="#010201"
MIX=Level(-15,0,"active",0,.2,.8,True)
W=Level(-72,-60,"weak")
ON=Level(-25,-10,"active")
UNKNOWN=Level()

def win(i,roles=(),*,db=-15,mix=None,lvl=None,tonal=False,centroid=None,register=None,percussion=()):
    states={k:ON if k in roles else W for k in ROLES}
    states.update(lvl or {})
    return Window(i*2.,(i+1)*2.,(replace(MIX,rms=db) if mix is None else mix,*(states[k] for k in ROLES)),
                  tonal,centroid,register,percussion)

def evi(windows=(),**kw):
    return Evidence(120.,(Section(0,0.,120.,"verse"),),tuple(windows) if windows else tuple(win(i) for i in range(60)),**kw)

def primary(kind,a,b,ev=None,role="voice"):
    return CueEvent(round(a*1000),round(b*1000),round((a-.12 if ev is None else ev)*1000),role,kind,"fixture")

def fixture(no):
    both=("guitar","vocals")
    bg=("bass","drums")
    if no==1:
        return evi([win(i,("piano",) if i else ()) for i in range(5)],
                   spans=(ActivitySpan("piano",2.2,2.4,9.,9.48),))
    if no==2:
        return evi([win(0,("piano","vocals"),lvl={"piano":replace(ON,rms=-30),"vocals":replace(ON,rms=-20)}),
                    *[win(i,("piano","vocals"),lvl={"piano":replace(ON,rms=-18),"vocals":replace(ON,rms=-28)}) for i in (1,2)]])
    if no==3:return evi([win(i,("piano","bass")) for i in range(3)])
    if no==4:return evi([win(0,both,lvl={"guitar":replace(ON,rms=-30),"vocals":replace(ON,rms=-20)}),
                         *[win(i,both,lvl={"guitar":replace(ON,rms=-18),"vocals":replace(ON,rms=-28)}) for i in (1,2)]])
    if no==5:
        return evi([win(i,both,lvl={"guitar":replace(ON,pan=-.3,width=.2,corr=.7,stereo=True),
                                   "vocals":replace(ON,pan=.3,width=.2,corr=.7,stereo=True)}) for i in range(3)])
    if no==6:return evi([win(i,mix=replace(MIX,width=.1 if i==0 else .4)) for i in range(3)])
    if no==7:return evi([win(i,("guitar",),tonal=True,centroid=v) for i,v in enumerate([100,100,400,400,500,500])])
    if no==8:return evi(primary=(primary("guitar-repeat",5,8,4.88,"guitar"),),repeats=(Repeat(4.88,1.),))
    if no==9:return evi([win(i,("guitar",),tonal=True,centroid=400) for i in range(4)])
    if no==10:return evi([win(i,("vocals",),register="high") for i in range(4)])
    if no==11:return evi(primary=(primary("pitch-up",4,6.4),primary("pitch-down",10,12.4)))
    if no==12:return evi([win(i,("guitar",) if 1<=i<=5 else ("vocals",)) for i in range(8)],
                         spans=(ActivitySpan("vocals",0,.2,2,2.48),ActivitySpan("vocals",14,14.2,16,None)))
    if no==13:return evi([win(i,("vocals","bass")) for i in range(4)])
    if no==14:return evi([win(i,("drums","guitar"),lvl={"drums":replace(ON,relative=-5)}) for i in range(4)])
    if no==15:return evi([win(i,("bass",)) for i in range(4)])
    if no==16:return evi([win(i,bg) for i in range(6)],grooves=(Cue("bass-bed",3,9,3,("bass",)),))
    if no==17:
        return evi(pulses=tuple(BassPulse(t,t+.18,t+2.75,3.,8.3) for t in (2,5,8,11,14)))
    if no in (18,19):
        return evi(cuts=(Cue("layer-gap",4,6.2,4.16,("bass","drums"),("vocals",)),
                         Cue("layer-return",6.48,7.70,6.48,("bass","drums"),("vocals",))))
    if no==20:return evi(texture=(Cue("texture",4,7.5,3.65,("bass:down","piano:up")),))
    if no==21:return evi([win(i,("bass","drums","guitar","vocals")) for i in range(4)])
    if no==22:return evi([win(i,both,db=-30) for i in range(4)])
    if no==23:return evi([win(i,both,db=-35) for i in range(6)],fades=(QuietFade(0,3,4,11,-17,-35),))
    if no==24:return evi([win(i,("drums",),percussion=("hat",)) for i in range(4)])
    if no==25:return replace(evi([win(i,both) for i in range(8)]),sections=(Section(0,0,8,"verse"),Section(1,8,16,"chorus")))
    raise AssertionError(no)

def neg(no,e):
    # Per-detector test removes only relevant type of evidence (not just the
    # global OFF switch); also test independent quiet-section guard for all.
    if no in (1,12):return replace(e,spans=())
    if no in (8,11):return replace(e,primary=())
    if no==16:return replace(e,grooves=())
    if no==17:return replace(e,pulses=())
    if no in (18,19):return replace(e,cuts=())
    if no==20:return replace(e,texture=())
    if no==23:return replace(e,fades=())
    if no==25:return replace(e,sections=(Section(0,0,120,"verse"),))
    return replace(e,windows=tuple(replace(w,levels=(MIX,)+tuple(UNKNOWN for _ in ROLES),
                                             tonal=False,centroid=None,register=None,percussion=()) for w in e.windows))

def features(c,pos):
    return dict(mapped=True,direct_fill=True,ai_section=c.section.label,ai_age=pos-c.section.start,
                ai_left=c.section.end-pos,kick_age=100.,next_kick=1000.)

def permit(c,plan):
    return Permit(track=plan.track,uid=plan.uid,epoch=7,current_epoch=7,wire_epoch=7,section_key=c.section.key,
                  brightness=3,current_brightness=3,room=ROOM,route="fill_to_bulk",due=True,route_allowed=True,
                  wire_acknowledged=True,lane_fresh=True,palette_approved=True,palette_proof="a"*24,pair=(A,B),
                  generated=100.,now=100.,allowed_until=103.,bulk_cost=.30,fill_cost=.043,rapid_return=.16,
                  hold=.23,since_last_spatial=3.,predecessor_ack=c.predecessor,predecessor_epoch=7,
                  event_id=c.event_id,runs=len(c.geometry))

class Tests(unittest.TestCase):
    def test_every_candidate_synthetic_positive_and_evidence_negative(self):
        for no in sorted(ALL_IDS):
            with self.subTest(effect=no):
                e=fixture(no);p=candidate_plan(TRACK,UID,e)
                found=[x for x in p.events if x.effect_id==no]
                self.assertTrue(found, f"no synthetic positive for {no}")
                self.assertFalse([x for x in candidate_plan(TRACK,UID,neg(no,e)).events if x.effect_id==no])
                self.assertFalse(candidate_plan(TRACK,UID,replace(e,sections=tuple(replace(s,label="intro") for s in e.sections))).events)
                hidden_silence=tuple(replace(w,levels=(replace(MIX,rms=-85,state="weak"),*w.levels[1:])) for w in e.windows)
                self.assertFalse(candidate_plan(TRACK,UID,replace(e,windows=hidden_silence)).events)
                for c in found:
                    self.assertGreaterEqual(c.end-c.start+1e-7,1.1)
                    self.assertGreaterEqual(c.start,c.evidence)
                    self.assertEqual(sum(c.geometry),200)
                    self.assertGreaterEqual(len(c.geometry),2)
                    self.assertLessEqual(len(c.geometry),6)
                    self.assertEqual(p.candidates_at(c.start),())
                    self.assertIn(c,p.candidates_at(c.start,{no}))
                    self.assertNotIn(c,p.candidates_at(c.end,{no}))

    def test_every_candidate_synthetic_permit_and_fail_closed(self):
        base=(A,)*200; intent=(A,)*100+(B,)*100
        for no in sorted(ALL_IDS):
            with self.subTest(effect=no):
                plan=candidate_plan(TRACK,UID,fixture(no))
                # Some short source cues intentionally cannot satisfy
                # optional fill->bulk long-gap gate, use the permitted
                # already-existing compact route for those at same budget.
                candidate=next(c for c in plan.events if c.effect_id==no)
                pos=candidate.start;f=features(candidate,pos);p=permit(candidate,plan)
                def run(P=p,F=f,B0=base,I=intent,E={no},position=pos):
                    return compile_effect(candidate,plan=plan,position_s=position,features=F,base=B0,intent=I,permit=P,enabled=E)
                out,reason=run()
                if out is None and reason=="fill_slot_denied":
                    # A section near the end cannot start optional fill->bulk;
                    # already due bulk can still be evaluated, not invented.
                    B0=tuple(A if (i//33)%2==0 else B for i in range(198))+(B,)*2
                    self.assertEqual(len(B0),200)
                    out,reason=run(replace(p,route="existing_bulk"),B0=B0)
                self.assertEqual(reason,"allow")
                self.assertEqual(len(out.pixels),200)
                self.assertTrue(all(sorted(bytes.fromhex(x[1:]))==[1,1,2] for x in out.pixels))
                self.assertLessEqual(sum(1 for _ in groupby(out.pixels)),6)
                self.assertGreaterEqual(out.hold,.23)
                for key,v in (("drum",True),("ai_drum",0),("ai_gap",0),("native_gradient",1),("weak_percussion",1),("ai_downbeat",True)):
                    self.assertEqual(run(F=dict(f,**{key:v})),(None,"protected"))
                self.assertEqual(run(E=set()),(None,"disabled"))
                self.assertEqual(run(E=["1"]),(None,"disabled"))
                self.assertEqual(run(P=replace(p,palette_approved=False)),(None,"optical_unapproved"))
                self.assertEqual(run(P=replace(p,epoch=8)),(None,"stale_identity"))
                self.assertEqual(run(P=replace(p,current_brightness=2)),(None,"stale_identity"))
                self.assertEqual(run(P=replace(p,due=False)),(None,"route_unproven"))
                self.assertEqual(run(P=replace(p,event_id="other")),(None,"route_unproven"))
                self.assertEqual(run(P=replace(p,runs=14)),(None,"route_unproven"))
                self.assertEqual(run(P=replace(p,lane_fresh=False)),(None,"timing_unproven"))
                self.assertEqual(run(P=replace(p,allowed_until=100.1)),(None,"window_too_short"))
                self.assertEqual(run(I=base),(None,"no_calculated_pair"))
                self.assertEqual(run(B0=("#000000",)*200),(None,"mask_or_budget"))
                self.assertEqual(run(position=candidate.end),(None,"stale_cue"))
                if candidate.predecessor:
                    self.assertEqual(run(P=replace(p,predecessor_ack=None)),(None,"predecessor_not_acknowledged"))

    def test_predecessor_proof_not_guessed_after_seek(self):
        for no in (11,17,19):
            p=candidate_plan(TRACK,UID,fixture(no))
            c=next(x for x in p.events if x.effect_id==no and x.predecessor)
            now=c.start
            result=compile_effect(c,plan=p,position_s=now,features=features(c,now),base=(A,)*200,intent=(A,)*100+(B,)*100,
                                  permit=replace(permit(c,p),predecessor_epoch=6),enabled={no})
            self.assertEqual(result,(None,"predecessor_not_acknowledged"))

    def test_existing_bulk_cannot_expand_packet_or_mask(self):
        plan=candidate_plan(TRACK,UID,fixture(21));c=next(x for x in plan.events if x.effect_id==21);pos=c.start
        prior=(A,)*100+(B,)*100
        out,why=compile_effect(c,plan=plan,position_s=pos,features=features(c,pos),base=prior,intent=prior,
                               permit=replace(permit(c,plan),route="existing_bulk"),enabled={21})
        self.assertIsNone(out);self.assertEqual(why,"extra_runs")

    def test_repeating_reference_deterministic_and_no_cross_section_memory(self):
        e=fixture(8);p=candidate_plan(TRACK,UID,e);
        p2=candidate_plan(TRACK,UID,replace(e,primary=e.primary+(primary("guitar-repeat",10,13,9.88,"guitar"),),
                                          repeats=e.repeats+(Repeat(9.88,1.),)))
        seq=[x for x in p2.events if x.effect_id==8]
        self.assertEqual(len(seq),2);self.assertEqual((seq[0].geometry,seq[0].flip),(seq[1].geometry,seq[1].flip))
        self.assertEqual(p,p2.__class__(p.track,p.uid,p.duration,tuple(p2.events[:1]),tuple(p2.starts[:1])))
        e=fixture(25);p=candidate_plan(TRACK,UID,e)
        self.assertEqual(len([x for x in p.events if x.effect_id==25]),1)

    def test_unknown_is_not_absence_and_untrusted_monostereo(self):
        e=fixture(15)
        z=[replace(w,levels=tuple(UNKNOWN if k=="drums" else w.level(k) for k in ("mix",*ROLES))) for w in e.windows]
        self.assertFalse([x for x in candidate_plan(TRACK,UID,replace(e,windows=tuple(z))).events if x.effect_id==15])
        e=fixture(5)
        z=[replace(w,levels=tuple(replace(w.level(k),stereo=False) for k in ("mix",*ROLES))) for w in e.windows]
        self.assertFalse([x for x in candidate_plan(TRACK,UID,replace(e,windows=tuple(z))).events if x.effect_id==5])

if __name__=="__main__":unittest.main()

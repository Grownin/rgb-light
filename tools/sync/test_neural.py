import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib

import neural_analyze as na
import neural_map as nm
import pilot_sync
from music_engine import Analyzer
from music_visuals import DEFAULTS, Renderer, quantize, settings


def sample():
    m=dict(id='test',analyzer_version=nm.VERSION,duration=10,beats=list(range(0,1000,50)),
           downbeats=[0,200,400,600,800],segments=[[0,400,'verse'],[400,1000,'chorus']])
    m['mix']=na.group_notes([(36,.2),(36,2.),(36,3.5),(38,4.7),(42,5.4)],10)
    m['drums']=na.group_notes([(36,2.03),(38,4.72),(46,5.41)],10)
    return m


class NeuralTests(unittest.TestCase):
    def test_missing_grid(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(na,'ROOT',Path(tmp)):
            data=dict(id='test',duration_samples=80000,rate=8000,
                      sections=[[0,'quiet',255],[400,'verse',150]],beats=[[50,80],[100,190]])
            for expected in ([100],[]):
                (Path(tmp)/'test.rgbz').write_bytes(zlib.compress(json.dumps(data).encode()))
                m=sample()|dict(beats=[],segments=[])
                with self.assertRaises(ValueError):
                    nm.validate(m,'test',10)
                na.fill_missing(m)
                score=nm.Score(nm.validate(m,'test',10))
                self.assertEqual(score.beats,expected)
                self.assertEqual(m['segments'],[[0,400,'break'],[400,1000,'verse']])
                score.apply(100,dict(pilot_status='C'))
                data['beats']=[]

    def test_musical_evidence(self):
        score=nm.Score(sample())
        self.assertEqual(score.kicks,[(200,235,70),(350,182,0)])
        self.assertEqual(score.accents,[(470,'snare')])
        for t,kind in [(403,'chorus'),(120,'verse'),(400,'chorus')]:
            f={'pilot_status':'B · demo'}
            score.apply(t,f)
            self.assertEqual(f['ai_section'],kind)

    def test_malformed(self):
        for key,value in [('duration',float('nan')),('id','other'),('beats',[50,20]),
                          ('analyzer_version','old'),('segments',[[10,3,'bad']])]:
            with self.assertRaises(ValueError):
                nm.validate(sample()|{key:value},'test',10)
        with self.assertRaises(ValueError):
            na.ticks([float('inf')],2)

    def test_analyzer_contract(self):
        def fake_analyze(path,**kwargs):
            self.assertTrue(kwargs['keep_byproducts'])
            Path('demix').mkdir()
            Path('demix/drums.wav').touch()
            return SimpleNamespace(beats=[.5,1.],downbeats=[.5],bpm=120,
                segments=[SimpleNamespace(start=0,end=10,label='verse')])
        old=Path.cwd()
        with tempfile.TemporaryDirectory() as folder,patch.dict(sys.modules,{
                'torch':SimpleNamespace(), 'allin1_infer':SimpleNamespace(analyze=fake_analyze)}), \
             patch.object(na,'transcribe',return_value=sample()['mix']) as drum:
            try:
                os.chdir(folder)
                m=na.infer('cpu',10,'test')
                self.assertEqual(m['beats'],[50,100])
                self.assertEqual([c.args[0].name for c in drum.call_args_list],['mix.wav','drums.wav'])
            finally:
                os.chdir(old)

    def test_play_and_fallback(self):
        uid='a'*64+'-80000'
        d=dict(id=uid,rate=8000,duration_samples=80000,fingerprint=[50]*1000,
               half=[],beats=[],frames=[[70,0,0,255]+[80]*12]*500,tempo=[[0,0,0]]*3,
               sections=[[0,'verse',255]],chroma=[[0]*14]*50,kicks=[])
        name=nm.PREFIX+'Synthetic'
        cfg=settings({'pilot':name},pilot_choices=(name,))
        with tempfile.TemporaryDirectory() as folder,patch.object(nm,'HOME',Path(folder)), \
             patch.object(pilot_sync,'load_track',return_value=d),patch.object(pilot_sync,'player_time') as clock:
            path=nm.filename(uid)
            path.parent.mkdir()
            path.write_bytes(b'broken')
            p=pilot_sync.Pilot()
            p.select(name)
            self.assertTrue(p.missing_ai)
            self.assertIsNotNone(p.tracker)
            path.write_bytes(zlib.compress(json.dumps(sample()|{'id':uid}).encode()))
            p.select(name)
            self.assertFalse(p.missing_ai)
            a,r=Analyzer(),Renderer(seed=7)
            for t in [1.96,2.08,4.72,1.1]:
                clock.return_value=t
                f=a.process([0]*320)
                p.apply([],f,cfg,.04)
                rgb,scene=r.render(f,cfg)
                out=p.paint(rgb,f,cfg,scene)
                self.assertIn('C · AI',f['pilot_status'])
                self.assertTrue(f['direct_fill'])
                self.assertEqual(len(set(out)),1)
                self.assertLessEqual(sum(bytes.fromhex(quantize(out[0],2)[1:])),5)
            p.select('Synthetic')
            self.assertIsNone(p.neural)

    def test_subsection_cut_inside_intro_and_no_drone_pulses(self):
        score=nm.Score(sample()|dict(segments=[[0,1000,"intro"]]))
        def features(values):
            rows=[[v,0,0,255,10,25,20,14] for v in values]
            return nm.Dynamics(dict(frames=rows,details=[[0]*5 for _ in rows]),score)
        self.assertFalse(features([20]*500).cuts)
        dynamic=features([8]*250+list(range(8,22))+[21]*26+[6]*210)
        self.assertEqual(len(dynamic.cuts),1)
        self.assertAlmostEqual(dynamic.cuts[0],580,delta=4)
        self.assertFalse(any(a<580<b for a,b,_ in dynamic.gradients))

    def test_bass_in_kit_gap_and_duplicate_rejection(self):
        score=nm.Score(sample())
        data=dict(frames=[[80,0,0,255,32,128,88,70] for _ in range(500)],
                  details=[[0]*5 for _ in range(500)])
        for i in (102,302,315):
            data["details"][i][4]=110
        data["details"][315][4]=84
        dynamic=nm.Dynamics(data,score)
        self.assertEqual(dynamic.bass,[600])
        self.assertEqual([t for t,q,c in score.kicks],[200,350])
        def render(t):
            f=dict(pilot_status='C',kick_age=999,next_kick=999,position=t/100,
                   genre_activity=0,palette_phase=0.)
            score.apply(t,f)
            dynamic.apply(t,f)
            frame=nm.paint([None]*12,f,(.75,1.,1.))
            self.assertEqual(len(set(frame)),1)
            return sum(bytes.fromhex(quantize(frame[0],2)[1:]))
        self.assertLess(render(606),render(680))
        self.assertEqual(render(606),render(606))

    def test_melodic_outro_uses_notes_not_autonomous_gradient(self):
        m=sample()
        m['segments']=[[0,1000,'outro']]
        m['mix']=m['drums']=na.group_notes([],10)
        data=dict(frames=[[30,0,0,255,20,30,60,40]]*500,
                  details=[[0]*5 for _ in range(500)])
        score=nm.Score(m)
        self.assertTrue(nm.Dynamics(data,score).gradients)
        for i in (70,130,190,250,310,370):
            data["details"][i][2]=110
        dyn=nm.Dynamics(data,score)
        self.assertFalse(dyn.gradients)
        self.assertEqual(len(dyn.notes),6)

    def test_metal_palette_and_fast_recovery(self):
        f=dict(ai_section='chorus',ai_age=5.,ai_left=4.,position=100.,ai_power=.9,
               ai_rise=.3,ai_pressure=.2,ai_index=0,ai_air=.6,ai_spark=0.,
               ai_note=0.,genre_activity=1.,palette_phase=.7)
        def rgb(age):
            return nm.paint([None],f|dict(kick_age=age,next_kick=42-age),(.75,1.,1.))[0]
        self.assertLess(max(rgb(0)),.35)
        self.assertGreater(max(rgb(21)),.85)
        colors=set()
        for f['ai_index'] in range(6):
            for f['ai_spark'] in (0.,1.):
                code=quantize(rgb(21),2)
                self.assertLessEqual(sum(bytes.fromhex(code[1:])),5)
                colors.add(code)
        self.assertGreaterEqual(len(colors),5)


class PhraseTests(unittest.TestCase):
    def test_tom_roll_reserves_only_one_accent(self):
        from neural_dynamics import Phrases
        from pilot_kicks import schedule
        m=sample()
        for source in ('mix','drums'):
            m[source]['tom']=[244,265,285]
        score=nm.Score(m)
        rows=[[40]*8 for _ in range(500)]
        rows[123][0]=75
        rows[133][0]=112
        rows[143][0]=89
        cues=Phrases(dict(frames=rows),score,'сладж-метал')
        self.assertEqual(cues.fills,[265])
        ticks=[t for t,_ in schedule(sorted(score.kicks+[(265,235,0)]),50)]
        self.assertEqual(ticks,[200,265,350])
        m['mix']['tom']=[]
        self.assertFalse(Phrases(dict(frames=rows),nm.Score(m),'ню-метал').fills)

    def test_sparse_only_for_deep_interlude_and_clear_on_seek(self):
        from neural_dynamics import Phrases
        m=sample()
        m['segments']=[[0,350,'verse'],[350,1600,'outro'],[1600,2000,'intro']]
        score=nm.Score(m)
        rows=[[90]*8 for _ in range(1000)]
        data=dict(frames=rows,details=[[0]*5 for _ in rows])
        self.assertFalse(Phrases(data,score,'электроника').gaps)
        rows[190:800]=[[10]*8 for _ in range(610)]
        cues=Phrases(data,score,'электроника')
        def render(t):
            f=dict(pilot_status='C',kick_age=999,ai_index=1,native_gradient=24)
            score.apply(t,f)
            cues.apply(t,f)
            return f
        self.assertEqual(render(800)['stride'],3)
        self.assertNotIn('native_gradient',render(800))
        self.assertNotIn('stride',render(1610))
        self.assertNotIn('stride',render(380))
        def pixels(t):
            f=render(t)|dict(position=t/100,kick_age=999,next_kick=999)
            return nm.paint([None]*12,f)
        self.assertEqual(pixels(800),pixels(900))

    def test_break_recovers_before_downbeat(self):
        from neural_dynamics import Phrases
        score=nm.Score(sample()|dict(segments=[[0,350,'verse'],[350,1800,'break']]))
        rows=[[100]*8 for _ in range(180)]+[[48]*8 for _ in range(720)]
        cues=Phrases(dict(frames=rows,details=[[0]*5 for _ in rows]),score,'электроника')
        def gap(t):
            f=dict(pilot_status='C',ai_index=1,native_gradient=18)
            score.apply(t,f)
            cues.apply(t,f)
            self.assertNotIn('native_gradient',f)
            return f['ai_gap']
        self.assertGreater(gap(500),.9)
        self.assertLess(gap(1400),.15)


class SectionContrastTests(unittest.TestCase):
    def cues(self,genre,segments,blocks,kicks):
        from neural_dynamics import Phrases
        rows=[]
        for duration,e,low,mid,hi in blocks:
            rows.extend([[e,0,0,255,low,low,mid,hi]]*(duration//2))
        m=sample()|dict(segments=segments)
        for source in ('drums','mix'):
            m[source]['kick']=kicks
        score=nm.Score(m)
        data=dict(frames=rows,details=[[0]*5 for _ in rows])
        cues=Phrases(data,score,genre)
        def render(t):
            f=dict(pilot_status='C',ai_index=sum(a<=t for a,_,_ in segments)-1,
                   kick_age=999,next_kick=999,position=t/100)
            score.apply(t,f)
            cues.apply(t,f)
            return f
        return cues.contrast,render

    def test_bass_falls_while_drum_grid_continues(self):
        plan,render=self.cues('электроника',[[0,500,'chorus'],[500,1200,'chorus']],
            [(500,100,100,100,100),(400,68,30,95,90),(300,100,100,100,100)],
            list(range(50,1200,50)))
        self.assertEqual(len(plan.valleys),1)
        self.assertEqual(render(700)['ai_effect'],'Спад баса')
        self.assertNotIn('ai_relax',render(950))

    def test_quiet_gap_waits_for_audio_then_marks_metal_return(self):
        plan,render=self.cues('сладж-метал',[[0,620,'inst'],[620,1200,'verse']],
            [(470,100,100,100,100),(150,3,2,5,6),(580,95,95,90,90)],
            [100,200,300,400,620,700,800,900,1000,1100])
        self.assertIn(400,plan.deep)
        self.assertEqual(plan.release[400],16)
        self.assertGreater(render(610)['ai_gap'],1.4)
        self.assertEqual(render(621)['ai_effect'],'Возврат')
        self.assertNotIn('ai_gap',render(621))

    def test_loud_bass_alone_is_not_a_broadband_peak(self):
        plan,render=self.cues('ню-метал',[[0,600,'chorus'],[600,1200,'chorus']],
            [(600,100,100,30,14),(600,100,100,100,100)],list(range(0,1200,50)))
        self.assertNotIn(0,plan.scenes)
        self.assertEqual(render(800)['ai_effect'],'Кульминация')

    def test_native_palettes_respect_rgb_budget(self):
        from engine import native_gradient
        from unittest.mock import Mock
        device=Mock()
        for variant in (10,11,12,13):
            native_gradient(device,2,24,variant)
            palette=device.api.call_args.kwargs['colors']
            self.assertTrue(all(sum(bytes.fromhex(c))<=255 for c in palette))
            self.assertGreater(len(set(palette)),3)


class ReactionTests(unittest.TestCase):
    def test_sparse_valley_is_one_fixed_upload(self):
        from engine import spaced_pixels
        from neural_dynamics import SectionContrast
        cues=SectionContrast.__new__(SectionContrast)
        cues.scenes={}
        cues.valleys=[(100,800)]
        cues.returns=[]
        uploads=set()
        for tick in range(160,750,4):
            f=dict(ai_index=0,ai_age=tick/100,ai_left=10.,kick_age=tick%50,
                   reserve_bass=True,native_gradient=24)
            cues.apply(tick,f)
            self.assertNotIn('native_gradient',f)
            self.assertNotIn('reserve_bass',f)
            rgb=nm.paint([None]*12,f)
            zones=[quantize(pixel,2) for pixel in rgb]
            uploads.add(tuple(spaced_pixels(zones,f['stride'])))
        self.assertEqual(len(uploads),1)
        pixels=uploads.pop()
        self.assertEqual(pixels[1::2],('#000000',)*100)
        self.assertEqual(pixels[::2],('#000102',)*100)

    def test_blue_tail_stays_blue_at_one_unit(self):
        f=dict(ai_section='intro',ai_age=4.,ai_left=1.,kick_age=999,next_kick=999,
               position=4.,ai_gap=1.12,ai_note=0.,ai_tint=(.93,.98,.9),ai_cool_tail=True)
        pixel=nm.paint([None],f)[0]
        for brightness in (1,2,3):
            r,g,b=bytes.fromhex(quantize(pixel,brightness)[1:])
            self.assertEqual(r,0)
            self.assertGreater(b,0)

    def test_seek_and_model_disagreement(self):
        from neural_reactions import Reactions
        score=nm.Score(sample())
        data=dict(frames=[[75]*16 for _ in range(500)],details=[[10]*5 for _ in range(500)])
        plan=Reactions(data,score,'рок')
        def render(t,age,diversity=65):
            f=dict(kick_age=age,ai_effect='Перелив')
            plan.apply(t,f,diversity)
            return f
        self.assertNotIn('ai_hit_gain',render(201,1))
        self.assertLess(render(351,1)['ai_hit_gain'],.4)
        before=render(205,5)
        self.assertIn('ai_overlay',before)
        render(670,320)
        self.assertEqual(render(205,5),before)
        self.assertNotIn('ai_overlay',render(205,5,0))

    def test_chroma_needs_confidence(self):
        from neural_reactions import Reactions
        changes=[]
        for confidence in (90,195):
            chroma=[]
            for i in range(50):
                c=[0]*12
                c[0 if i<20 else 5]=255
                chroma.append(c+[0,confidence])
            data=dict(frames=[[75]*16 for _ in range(500)],details=[[10]*5 for _ in range(500)],chroma=chroma)
            plan=Reactions(data,nm.Score(sample()),'рок')
            changes.append(plan.plan[-1][3])
        self.assertEqual(changes,[0.,1.])


class AutoMusicTests(unittest.TestCase):
    def test_metadata_disambiguation(self):
        from music_follow import identify
        item=dict(tags={'TITLE':'Test','artist':'Artist'},id='x-80000',path='/dir/1 Test.flac')
        meta={'xesam:title':'test','xesam:artist':['artist'],'mpris:length':10000000}
        self.assertEqual(identify(meta,{'first':item}),'first')
        self.assertIsNone(identify(meta,{'first':item,'second':item}))
        self.assertIsNone(identify(meta|{'mpris:length':20000000},{'first':item}))
        self.assertEqual(identify({'xesam:url':'file:///dir/1%20Test.flac'},{'first':item}),'first')

    def test_single_album_alias_requires_unique_exact_title_artist_and_duration(self):
        from music_follow import identify
        meta={"xesam:title":"Planet Telex","xesam:artist":["Radiohead"],"xesam:album":"The Bends","mpris:length":259200000}
        single={"id":"x-2073600","path":"/music/single.flac","tags":{"title":"Planet Telex","artist":"Radiohead","album":"High & Dry / Planet Telex"}}
        remix={"id":"x-2073600","tags":{"title":"Planet Telex (Mix)","artist":"Radiohead","album":"The Bends"}}
        self.assertEqual(identify(meta,{"single":single,"remix":remix}),"single")
        self.assertIsNone(identify(meta,{"single":single,"duplicate":single}))
        self.assertIsNone(identify(meta|{"mpris:length":260500000},{"single":single}))
        self.assertIsNone(identify(meta|{"xesam:artist":["Different"]},{"single":single}))
        album=single|{"tags":single["tags"]|{"album":"The Bends"}}
        self.assertEqual(identify(meta,{"single":single,"album":album}),"album")

    def test_tagless_track_requires_exact_name_and_duration(self):
        from music_follow import identify
        item=dict(tags={'album':'JPOP.ru'},id='x-80000',path='/music/01. メトロ.flac')
        title={'xesam:title':'メトロ','mpris:length':10000000}
        self.assertEqual(identify(title,{'disc — 01. メトロ':item}),'disc — 01. メトロ')
        self.assertIsNone(identify(title|{'mpris:length':30000000},{'disc — 01. メトロ':item}))
        self.assertIsNone(identify(title|{'xesam:title':'メト'},{'disc — 01. メトロ':item}))
        self.assertIsNone(identify(title,{'disc — 01. メトロ':item,'other':item}))

    def test_switch_pause_unknown(self):
        import music_follow as mf
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/'tracks.json').write_text('[]')
            (root/'catalog.json').write_text(json.dumps({k:dict(tags={'title':k,'artist':'test'},id='x-80000') for k in ['One','Two']}))
            follow=mf.Follow.__new__(mf.Follow)
            follow.stop=Mock()
            sequence=iter([('Playing','One'),('Paused','One'),('Playing','Two'),('Playing','Other')])
            def poll():
                state,title=next(sequence)
                return dict(PlaybackStatus=state,Metadata={'xesam:title':title,'xesam:artist':['test'],'mpris:length':10000000})
            results=[]
            def wait(seconds):
                results.append(follow.result)
            follow.stop.wait.side_effect=wait
            follow.stop.is_set.side_effect=lambda:len(results)==4
            with patch.object(mf,'ROOT',root),patch.object(mf,'properties',poll),patch.object(mf,'filename',return_value=root/'catalog.json'),patch.object(pilot_sync,'Pilot') as player:
                follow.run()
                self.assertEqual([c.args[0] for c in player.return_value.select.call_args_list],[nm.PREFIX+'One',nm.PREFIX+'Two'])
                self.assertEqual([bool(p) for p,_ in results],[True,False,True,False])

    def test_blackout_and_relit(self):
        from neural_dynamics import Phrases
        score=nm.Score(sample()|dict(segments=[[0,1000,'intro']]))
        score.kicks=[(200,235,0),(600,235,0)]
        data=dict(frames=[[90]*8]*125+[[15]*8]*175+[[90]*8]*200,details=[[0]*5]*500)
        plan=Phrases(data,score,'электроника')
        def render(t):
            f=dict(ai_index=0,ai_age=t/100,ai_left=10-t/100,ai_section='intro',kick_age=999)
            plan.apply(t,f)
            return quantize(nm.paint([None],f)[0],2)
        self.assertEqual(render(410),'#000000')
        self.assertNotEqual(render(590),'#000000')


class StemTests(unittest.TestCase):
    def render(self, row, age=100):
        import stem_light
        f=dict(ai_section='verse',ai_age=5.,ai_left=5.,kick_age=age,next_kick=95,
               position=1.,ai_effect='Тест')
        stem_light.apply([row],0,f)
        return nm.paint([None],f)[0]

    def test_voice_and_drums(self):
        plain=self.render([0]*7)
        singing=self.render([240,0,0,0,0,0,0])
        self.assertGreater(singing[0]/singing[2],plain[0]/plain[2])
        bass=self.render([0,180,0,0,255,0,0])
        drum=self.render([0,0,220,0,0,255,0],0)
        self.assertLess(max(drum),max(bass))
        self.assertLess(max(bass),max(plain))
        self.assertGreater(max(self.render([190]*4+[0,0,190])),max(plain))

    def test_keep_drop(self):
        import stem_light
        f=dict(ai_gap=1.,ai_fade=0.,kick_age=10)
        stem_light.apply([[255]*7],0,f)
        self.assertEqual(nm.paint([None],f),[(0.,0.,0.)])


class HatTests(unittest.TestCase):
    def test_pair_swap_and_kick_protection(self):
        from engine import pair_pixels
        from neural_reactions import HatPairs
        a,b=[pair_pixels('#010002',i) for i in (0,1)]
        self.assertEqual(a[:4],['#010002']*2+['#000000']*2)
        self.assertEqual(a.count('#000000'),100)
        self.assertTrue(all(x!=y for x,y in zip(a,b)))
        score=nm.Score(sample())
        for k in ('mix','drums'):
            score.m[k]['hat']=list(range(40,1000,43))
        plan=HatPairs(score,[500],1000,'рок')
        phases=set()
        for t in range(0,1000,4):
            f={}
            plan.apply(t,f,.56)
            if 'ai_pair' in f:
                self.assertGreater(abs(t-500),30)
                phases.add(f['ai_pair'])
        self.assertEqual(phases,{0,1})


class BassLightTests(unittest.TestCase):
    def test_motion_only_on_exposed_notes(self):
        from neural_reactions import BassLights,trail_pixels
        rows=[[20,150,0,160,0,0,0] for _ in range(300)]
        rows[100][4]=240
        self.assertFalse(BassLights(rows,[225]).hits)
        plan=BassLights(rows,[])
        frames=[]
        for t in (200,240,280):
            f=dict(next_kick=1000,ai_section='verse')
            plan.apply(t,f)
            pixels=trail_pixels(f['ai_trail'])
            self.assertEqual(len(pixels),200)
            self.assertEqual(sum(bool(g) for r,g,b in pixels),45)
            frames.append(pixels)
        self.assertNotEqual(frames[0],frames[1])
        for block in ('ai_pair','native_gradient','ai_gap'):
            f={block:1}
            plan.apply(200,f)
            self.assertNotIn('ai_trail',f)


class ArrangementTests(unittest.TestCase):
    def test_local_accents(self):
        from engine import accent_pixels
        for i in range(5):
            colors=accent_pixels('#010002',dict(ai_fifth=i))
            self.assertEqual(colors.count('#000000'),40)
            self.assertEqual(colors[i*40:i*40+40],['#000000']*40)
        self.assertEqual(accent_pixels('#000202',dict(ai_omit=0))[::3],['#000000']*67)

    def test_kicks_override_lattice_and_voice_overrides_pairs(self):
        from neural_reactions import ArrangementCues
        cues=ArrangementCues([[170,90,15,80,0,0,0]]*500,nm.Score(sample()),'альтернативный рок')
        f=dict(ai_section='verse',ai_index=0,ai_lattice=True,stride=2,kick_age=12,next_kick=44,ai_pair=0)
        cues.apply(150,f)
        for field in ('ai_lattice','stride','ai_pair'):
            self.assertNotIn(field,f)
        self.assertGreater(f['ai_hit_gain'],1.)

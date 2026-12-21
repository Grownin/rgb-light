from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

import pilot_play as player
import pilot_sync as sync
from pilot_analyze import Envelope
from music_visuals import DEFAULTS, Renderer
from music_engine import Analyzer


class PilotTests(unittest.TestCase):
    def test_cool_intro_gradients(self):
        from engine import native_gradient
        from unittest.mock import Mock
        proxy=Mock()
        for b in (1,2,3):
            for variant in range(4,8):
                native_gradient(proxy,b,25,variant)
                for color in proxy.api.call_args.kwargs["colors"]:
                    r,g,blue=bytes.fromhex(color)
                    self.assertLessEqual(r,blue)
                    self.assertLessEqual(sum(v*b//100 for v in (r,g,blue)),255*b//100)

    def test_light_percussion_dips_and_recovers(self):
        from pilot_texture import Texture
        from music_visuals import quantize
        levels=[]
        for age in (0,16,32,48,70):
            f=dict(treble_age=age,phase_light=144+age/100)
            frame=Texture.paint([None]*12,f)
            self.assertEqual(len(set(frame)),1)
            levels.append(sum(bytes.fromhex(quantize(frame[0],2)[1:])))
        self.assertEqual(levels,[2,2,3,4,4])

    def test_repeated_phrase_and_silence(self):
        from pilot_phrases import repeats
        rng=random.Random(23)
        motif=[[rng.randint(40,150) for _ in range(5)] for _ in range(174)]
        data=dict(frames=[[90]*8]*870,details=motif*5)
        period,occurrences=repeats(data)
        self.assertEqual(period,348)
        self.assertGreaterEqual(len(occurrences),4)
        data["details"]=[[0]*5]*870
        self.assertEqual(repeats(data),(0,[]))

    def test_offbeat_treble_does_not_trigger_upload(self):
        from pilot_phrases import sparse_drums
        hits=list(range(50,1000,44))
        hits[10]+=22
        details=[[0,0,0,0,0] for _ in range(550)]
        for t in hits:
            details[t//2+2][3]=150
        accents=sparse_drums(dict(details=details),hits)
        self.assertNotIn(hits[10],accents)
        self.assertGreater(len(accents),3)
        self.assertTrue(all(b-a>=74 for a,b in zip(accents,accents[1:])))

    def test_direct_bass_accents_follow_upper_bass_attacks(self):
        from pilot_phrases import bass_entries
        rows=[[0]*8 for _ in range(500)]
        details=[[0]*5 for _ in rows]
        for i in (90,110,300):
            details[i][4]=140 if i==90 else 90
            rows[i][5]=120
        self.assertEqual(bass_entries(dict(frames=rows,details=details),900),[176,596])

    def test_artist_profiles_and_mixed_palette(self):
        import artist_colors as ac
        from pilot_genre import Profile
        data=dict(details=[[0]*5]*500+[[100]*5]*500)
        profile=Profile("пост-рок","sludge metal",data)
        self.assertGreater(profile.timeline[-1][1],profile.timeline[0][1])
        self.assertGreater(profile.timeline[0][1],Profile("пост-рок","",data).timeline[0][1])
        self.assertEqual(Profile("авто","ambient",data).name,"эмбиент")
        palette=ac.palette("синий+фиол")
        self.assertEqual(palette,[ac.parse("синий"),ac.parse("фиолетовый")])
        self.assertEqual(len(ac.palette("белый + синий и красный")),3)
        self.assertIsNone(ac.palette("все"))
        frame=ac.apply([(.6,0.,0.)]*12,palette,{"palette_phase":1.})
        self.assertTrue(all(max(c)==.6 for c in frame))
        self.assertGreater(len(set(frame)),5)

    def test_smooth_intro_preserves_quantized_level(self):
        from pilot_texture import Texture
        from music_visuals import quantize
        texture=Texture(dict(frames=[[90,0,0,255,50,110,110,80]]*700,
                             details=[[90,0,0,130,0] if i%25==0 else [0]*5 for i in range(700)]))
        frames=[]
        for t in range(200,1000,4):
            f=dict(smooth_intro=True,palette_phase=t/200)
            texture.apply(t,f)
            self.assertEqual(f["accent"],0)
            frames.append(tuple(quantize(c,2) for c in texture.paint([None]*12,f)))
        self.assertGreater(len(set(frames)),10)
        self.assertEqual(len({sum(bytes.fromhex(c[1:])) for frame in frames for c in frame}),1)

    def test_bass_survives_subbass_gap_after_tonal_intro(self):
        from pilot_arrangement import Arrangement
        opening=[34,0,0,255,4,40,74,43]
        full=[96,0,0,255,70,120,122,82]
        gap=[75,0,0,255,10,111,105,67]
        rows=[opening]*700+[full]*400+[gap]*250+[full]*400
        details=[[85 if row==full else 0,0,0,0,0] for row in rows]
        auto=Arrangement(dict(frames=rows,details=details))
        self.assertIsNotNone(auto.texture)
        self.assertNotEqual(auto.at(2400)[0],"break")
        self.assertIn(1400,auto.texture.entries)
        f=dict(pilot_status="")
        auto.apply(2400,f)
        self.assertTrue(all(max(c)>.3 for c in auto.paint([(0,0,0)]*12,f)))

    def test_tonal_intro_ignores_transients_and_lifts_sustained_midrange(self):
        from pilot_texture import Texture
        rows=[[28,0,0,255,7,48,70,40]]*700+[[58,0,0,255,8,55,116,52]]*500
        details=[[0]*5 for _ in rows]
        details[600]=[80,0,180,140,0]
        texture=Texture(dict(frames=rows,details=details))
        def level(t):
            f={}
            texture.apply(t,f)
            self.assertEqual(f["accent"],0.)
            return sum(max(c) for c in texture.paint([(0,0,0)]*12,f))
        self.assertGreater(level(1700),level(1204)+1.8)

    def test_wide_accents_require_repeated_coincident_drums(self):
        from pilot_texture import Texture
        rows=[[90,0,0,255,52,110,120,80]]*1200
        details=[[0]*5 for _ in rows]
        for i in (150,800,825,850,875,900):
            details[i]=[75,0,0,130,0]
        texture=Texture(dict(frames=rows,details=details))
        for t,wide in [(304,False),(1704,True)]:
            f={}
            texture.apply(t,f)
            self.assertEqual(f["wide"],wide)
            self.assertGreater(f["accent"],.5)

    def test_color_file_preserves_brightness_and_piano(self):
        import artist_colors as ac
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/"catalog.json").write_text(json.dumps({"song":{"tags":{"Artist":"Radiohead"}}}))
            with patch.object(ac,"ROOT",root),patch.object(ac,"FILE",root/"colors.txt"):
                ac.FILE.write_text("radiohead = зелёный\n")
                base=ac.lookup("song")
                self.assertEqual(base,ac.parse("#00ff00"))
                frame=[(.75,0.,0.)]
                self.assertEqual(ac.apply(frame,base,{}),[(0.,.75,0.)])
                self.assertIs(ac.apply(frame,base,{"layer":"steps"}),frame)
                ac.FILE.write_text("Radiohead = \n")
                self.assertIsNone(ac.lookup("song"))

    def test_piano_gaps_follow_notes(self):
        from engine import spaced_pixels
        from pilot_layers import Layers
        layer=Layers({}, {})
        layer.sections=[(0,230,"steps",[(40,1.),(90,1.),(160,1.)])]
        for t,gap in [(10,0),(40,1),(89,1),(90,2),(160,1)]:
            f={}
            layer.apply(t,f)
            self.assertEqual(f["white_gap"],gap)
            zones=["#010001"]*12
            pixels=spaced_pixels(zones,3,gap,2)
            self.assertEqual(pixels[::3],["#010001"]*67)
            self.assertEqual(pixels.count("#010101"),[0,67,66][gap])
            self.assertNotIn("#010101",spaced_pixels(zones,3,gap,1))

    def test_gentle_and_regional_dips(self):
        from pilot_layers import Layers
        layer=Layers({},{"gentle":[[0,10]],"regional":[[10,20]]})
        for t in (100,1000):
            f={"kick_age":0}
            layer.apply(t,f)
            frame=layer.finish([(0.,.1,.2)]*12,f)
            self.assertEqual(sum(max(c)>.7 for c in frame),12 if t==100 else 8)

    def test_opening_without_bass_is_not_a_drop(self):
        from pilot_arrangement import segments
        rows=[[0]*8]*25+[[90,0,0,0,0,0,80,120]]*500
        self.assertEqual(segments(dict(frames=rows,details=[[0]*5]*525)),
                         [(0,"quiet"),(50,"intro")])

    def test_manual_track_only(self):
        f = Analyzer().process([0]*320)
        before = dict(f)
        pilot = sync.Pilot()
        pilot.apply([],f,DEFAULTS,0)
        self.assertEqual(f,before)
        with patch.object(sync,"load_track",side_effect=FileNotFoundError):
            pilot.apply([],f,DEFAULTS|{"pilot":"Monolith"},0)
        self.assertIn("Импакт",f["pilot_status"])
        frame = [(1,0,0)]*12
        self.assertIs(pilot.paint(frame,f,DEFAULTS,"Пик"),frame)

    def test_drones_and_weak_bass_are_not_kicks(self):
        from pilot_kicks import kick_map
        import math
        rows = [[60,0,0,255,round(60+4*math.sin(k/4)),110,70,70] for k in range(500)]
        self.assertEqual(kick_map(rows),[])
        for start in (150,310):
            for j in range(16):
                rows[start+j][4:6] = [170,200]
        rows[250][4:6] = [66,145]
        events = kick_map(rows)
        self.assertEqual([t for t,_,_ in events],[300,620])

    def test_section_peak_priority(self):
        from pilot_kicks import schedule
        self.assertEqual(schedule([(10,230,0),(30,235,90),(72,230,110),(80,220,0)],50),
                         [(10,False),(72,True)])
        events = schedule([(k,230,0) for k in range(0,1000,10)],50)
        self.assertTrue(all(b-a>=40 for (a,_),(b,_) in zip(events,events[1:])))

    def test_mapped_drums_without_tempo(self):
        data = dict(id="song", fingerprint=[50]*500,half=[],beats=[],
                    frames=[[70,0,0,255]+[80]*12]*250,sections=[[0,"verse",255]],
                    tempo=[[0,0,0],[400,0,0]],chroma=[[0]*14]*25,
                    kicks=[(40,255,200),(120,250,0)])
        cfg = DEFAULTS|dict(pilot="Monolith")
        pilot,renderer = sync.Pilot(),Renderer(seed=7)
        counts = []
        with patch.object(sync,"load_track",return_value=data), patch.object(sync,"player_time") as clock:
            for i in range(1,45):
                clock.return_value=i*.04
                f = Analyzer().process([0]*320)
                f.update(time=i*.04,impact=True,drum=True,strong_bass=True)
                pilot.apply([],f,cfg,0.)
                frame,scene = renderer.render(f,cfg)
                result = pilot.paint(frame,f,cfg,scene)
                counts.append(sum(max(c)>.8 for c in result))
        self.assertEqual(counts[:9],[0]*9)
        self.assertEqual(counts[9],12)
        self.assertEqual(counts[15:29],[0]*14)
        self.assertEqual(counts[29],8)
        self.assertEqual(renderer.rhythm.count,2)

    def test_dip_single_monotone_return(self):
        cfg = DEFAULTS|dict(pilot="Monolith")
        renderer = Renderer(seed=7)
        f = Analyzer().process([50]*320)
        f.update(mapped=True, pilot_style="dip",next_kick=600,structure="verse")
        values = []
        for i in range(40):
            f.update(time=i*.04,impact=i==5,drum=i==5)
            frame,_ = renderer.render(f,cfg)
            levels = [max(c) for c in frame]
            self.assertAlmostEqual(min(levels),max(levels))
            values.append(round(max(levels),3))
        self.assertEqual(values[:5],[.8]*5)
        self.assertLess(values[5],.3)
        self.assertEqual(values[5:],sorted(values[5:]))
        self.assertEqual(values[-1],.8)

    def test_quiet_palette_holds_through_tonal_changes(self):
        p = sync.Pilot()
        p.select(sync.LIVE)
        frame = [(.5,.35,.12)]*12
        f = dict(mapped=True,still=True,pilot_style="strong",break_mix=0.)
        first = p.paint(frame,f,DEFAULTS,"Волна")
        for i in range(1,65):
            f.update(tonic=i%12,position=i*.04)
            self.assertEqual(p.paint(frame,f,DEFAULTS,"Зеркало"),first)
        f["break_mix"]=1.
        last = p.paint(frame,f,DEFAULTS,"Зеркало")
        self.assertNotEqual(first,last)
        self.assertEqual(last,p.paint(frame,f,DEFAULTS,"Волна"))
        self.assertTrue(all(abs(max(c)-.5)<1e-8 for c in last))

    def test_art_direction_only_promotes_an_observed_hit(self):
        data = dict(kicks=[(16000,220,120),(17072,215,135),(17216,230,0)])
        styled = sync.style_events(data,dict(mute_peaks=[[158,165]],peak_near=[172,210]))
        self.assertEqual(sync.schedule(styled,50),[(16000,False),(17072,False),(17216,True)])
        self.assertEqual(data["kicks"][0][2],120)

    def test_spectral_residual_needs_repeated_attacks(self):
        from pilot_kicks import refine_kicks
        def events(times):
            rows = [[0]*16 for _ in range(300)]
            spectra = [[10]*10 for _ in rows]
            for t in times:
                rows[t][4:6]=[135,180]
                spectra[t][6] = 210
            return refine_kicks(rows,spectra,[])
        self.assertEqual(events([]),[])
        self.assertEqual(events([100]),[])
        self.assertEqual(len(events([60,90,120,150,180])),5)

    def test_sparse_pixels_use_physical_indices(self):
        from engine import spaced_pixels
        zones = ["#010001"]*12
        for stride,expected in ((2,100),(3,67)):
            pixels=spaced_pixels(zones,stride)
            self.assertEqual(len(pixels),200)
            self.assertEqual(pixels.count("#010001"),expected)
            self.assertEqual([i for i,c in enumerate(pixels) if c!="#000000"],
                             list(range(0,200,stride)))

    def test_approximate_boundary_and_spectral_events(self):
        from pilot_passages import boundary,attacks
        rows = [[v,0,0,0,v,0,v] for v in [120]*205+[10]*195]
        self.assertEqual(boundary(rows,5.8,-1),410)
        energy = [[0]*5 for _ in rows]
        self.assertFalse(attacks(energy,0,800,(0,.8,40)))
        for i in (20,30,100,160):
            energy[i][0]=120
        ticks = [t for t,_ in attacks(energy,0,800,(0,.8,40))]
        self.assertEqual(ticks,[36,196,316])

    def test_sparse_latency_never_rewinds(self):
        from pilot_passages import Passages
        p=Passages({"frames":[[0]*16]*400,"details":[[0]*5]*400},
                   {"passages":[[1,3,"cymbal"],[3,5,"shimmer"]]})
        self.assertEqual(p.sparse_spans,[(100,500)])
        positions=[t+p.ahead(t,18,66) for t in range(600)]
        self.assertEqual(positions,sorted(positions))
        self.assertEqual(positions[490],508)
        self.assertEqual(positions[282],348)
        self.assertLessEqual(max(b-a for a,b in zip(positions,positions[1:])),2)

    def test_piano_and_guitar_pulses(self):
        from pilot_passages import paint
        for kind in ("piano","guitar"):
            f=dict(passage=kind,pass_time=1,remaining=2,voice=0,kick_age=100)
            frame=[(0.,.5,0.)]*12
            still=paint(frame,f)
            hit=paint(frame,f|dict(voice=1.))
            self.assertLess(max(still[0]),max(hit[0]))
            self.assertTrue(all(g==0 and r>0 and b>0 and max(r,b)<=1 for r,g,b in hit))

    def test_second_drum_only_moves_half_the_strip(self):
        from pilot_layers import Layers,paint_layer
        rows=[[0]*5 for _ in range(200)]
        rows[52][0]=rows[67][0]=200
        layers=Layers({"details":rows},{"layers":[[0,4,"pairs"]]})
        layers.prepare([100,180])
        f={"kick_age":30}
        layers.apply(130,f)
        frame=[(0.,.3,.8)]*12
        self.assertEqual(sum(a!=b for a,b in zip(frame,paint_layer(frame,f))),6)
        layers.apply(167,f)
        self.assertEqual(paint_layer(frame,f),frame)

    def test_actual_blackout_then_gradient(self):
        from pilot_layers import Layers,paint_layer
        layers=Layers({"details":[]},{"layers":[[49,52,"blackout"]]})
        frame=[(.6,0.,0.)]*12
        f={"kick_age":1000}
        layers.apply(4950,f)
        self.assertEqual(paint_layer(frame,f),[(0.,0.,0.)]*12)
        layers.apply(5150,f)
        self.assertEqual(len(set(paint_layer(frame,f))),12)

    def test_intro_uses_single_block(self):
        from pilot_layers import Layers
        rows=[[0]*5 for _ in range(500)]
        rows[60][3]=200
        layers=Layers({"details":rows},{"layers":[[0,7.46,"brass"]]})
        f=dict(stride=2)
        layers.apply(120,f)
        self.assertEqual(f["stride"],1)
        self.assertEqual(f["detail"],1.)

    def test_weight_preserves_peak_and_lowers_background(self):
        from pilot_layers import Layers,paint_layer
        layers=Layers({"details":[]},{"layers":[[0,2,"weight"]]})
        f=dict(kick_age=0,section_peak=False)
        layers.apply(75,f)
        out=paint_layer([(0.,.58,.29),(0.,1.,.5)],f)
        self.assertEqual(out[1],(0.,1.,.5))
        self.assertAlmostEqual(out[0][1],.42)

    def test_automatic_sections_follow_audio_not_position(self):
        from pilot_arrangement import Arrangement
        for pad in (0,350):
            loud=[155,0,0,255,75,170,130,120]
            gap=[90,0,0,255,7,82,140,118]
            rows=[loud]*(450+pad)+[gap]*200+[loud]*400
            features=[[175 if i%25==0 and rows[i]==loud else 0,0,0,0,0] for i in range(len(rows))]
            auto=Arrangement(dict(frames=rows,details=features))
            self.assertEqual(auto.at(pad*2+500)[0],"peak")
            self.assertEqual(auto.at(pad*2+1000)[0],"break")
            self.assertEqual(auto.at(pad*2+1530)[0],"peak")
            self.assertIn((900+pad*2,"break"),auto.spans)
            self.assertTrue(all(not 900+2*pad<=t<1300+2*pad for t,_,_ in auto.events([])))

    def test_automatic_render_at_real_brightness(self):
        from pilot_arrangement import Arrangement
        from music_visuals import quantize
        def budget(kind,age,beat):
            frame=Arrangement.paint([(.4,0,.4)]*12,
                dict(part=kind,part_age=age,note_level=0,kick_age=beat))
            return sum(sum(bytes.fromhex(quantize(c,2)[1:])) for c in frame)
        self.assertEqual(budget("peak",1,0),60)
        self.assertEqual(budget("peak",1,35),12)
        self.assertEqual(budget("break",.3,0),0)
        self.assertGreater(budget("rise",4,0),budget("rise",.1,0))

    def test_flat_silence_has_no_automatic_kicks(self):
        from pilot_arrangement import Arrangement
        auto=Arrangement(dict(frames=[[0]*16]*400,details=[[0]*5]*400))
        self.assertEqual(auto.events([]),[])
        self.assertEqual(auto.spans,[])

    def test_marker_uses_whole_seconds(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(player,"ROOT",Path(folder)):
            player.mark("Monolith",sync.LIVE,125.3)
            player.mark("Supermoon","Supermoon",183.2)
            self.assertEqual((Path(folder)/"marks.txt").read_text().splitlines(),
                             ["Monolith · A · 2:05","Supermoon · B · 3:03"])

    def test_clock_expiry(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(sync,"CLOCK",Path(folder)/"clock"), \
             patch.object(sync.time,"monotonic",return_value=18.):
            sync.CLOCK.write_text(json.dumps(["abc",17.95,33.]))
            self.assertAlmostEqual(sync.player_time("abc"),33.05)
            self.assertIsNone(sync.player_time("bad"))
            sync.CLOCK.write_text(json.dumps(["abc",17.5,33.]))
            self.assertIsNone(sync.player_time("abc"))

    def test_gain_pause_seek(self):
        rng = random.Random(12)
        pcm = [v for i in range(900) for v in [rng.randint(100,14000)]*80]
        def trace(offset):
            e = Envelope()
            return [e.tick(pcm[j:j+80]) for j in range(offset,len(pcm)-79,80)]
        tracker = sync.Tracker(trace(0),[trace(o) for o in (20,40,60)])
        for start in (0,42000,15200):
            for i in range(start,start+16000,320):
                tracker.feed([x//2 for x in pcm[i:i+320]])
            self.assertIsNotNone(tracker.pos)
            self.assertLessEqual(abs(tracker.pos*80+tracker.phase*20-start-16000),240)
            tracker.feed([0]*320)
            tracker.feed([0]*320)
            self.assertIsNone(tracker.pos)

    def test_player_keys(self):
        # No service, desktop, device or music files needed.
        state = dict(settings={"pilot":sync.LIVE},mode="idle",brightness=2)
        calls = []
        def service(body=None):
            if body:
                calls.append(body)
                state["settings"].update(body.get("settings",{}))
                if body["op"]!="settings":
                    state["mode"]=body["op"]
            return state
        with tempfile.TemporaryDirectory() as folder, patch.object(player,"CLOCK",Path(folder)/"clock"), \
             patch.object(player,"request",service),patch.object(player,"Output") as out,\
             patch.object(player,"termios"),patch.object(player,"tty"),patch.object(player,"select") as select,\
             patch.object(player.subprocess,"Popen") as proc,patch.object(os,"read",side_effect=[
                 b"a",b"b",b" ",b" ",b"\x1b[C".lower(),b"\x1b[D".lower(),b"q"]),redirect_stdout(StringIO()):
            select.select.return_value = ([0],[],[])
            out.return_value.write.return_value = .02
            proc.return_value.stdout.read.return_value = bytes(player.BLOCK)
            player.play("Monolith","track.flac","uid",0,False)
            self.assertFalse(player.CLOCK.exists())
            self.assertEqual(out.return_value.flush.call_count,4)
            self.assertEqual([d["op"] for d in calls],["music","settings","settings","stop","settings"])
            self.assertEqual(calls[1]["settings"]["pilot"],sync.LIVE)
            self.assertEqual(calls[2]["settings"]["pilot"],"Monolith")
            self.assertTrue(all(d["brightness"]==2 for d in calls))


if __name__=="__main__":
    unittest.main()

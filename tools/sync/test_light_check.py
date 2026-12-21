import unittest
from contextlib import nullcontext
from unittest.mock import patch
import light_check as lc


class LightCheckTests(unittest.TestCase):
    def test_budget_and_blocks(self):
        for brightness in range(1,lc.LIMIT+1):
            for stages in lc.STAGES.values():
                for stage,seconds,_ in stages:
                    baseline=lc.pixels(stage,0,brightness)
                    self.assertEqual(baseline,lc.pixels(stage,2*seconds,brightness))
                    for _,frame in lc.plan(stage,seconds,brightness):
                        self.assertEqual(len(frame),200)
                        self.assertLessEqual(1+sum(x!=y for x,y in zip(frame,frame[1:])),12)
                        for color in set(frame):
                            self.assertEqual(sum(bytes.fromhex(color[1:])),255*brightness//100)

    def test_smoother_changes_fewer_pixels(self):
        prev=lc.pixels("2B",0,2)
        for i,(_,frame) in enumerate(lc.plan("2B",18,2),1):
            self.assertLessEqual(sum(x!=y for x,y in zip(frame,prev)),34)
            self.assertAlmostEqual(sum(int(x[1:3],16) for x in frame),200*min(i,36-i)/6,delta=.5)
            prev=frame
        for t in (0,9,18):
            self.assertEqual(lc.pixels("2A",2*t,2),lc.pixels("2B",2*t,2))

    def test_dry_run_both_tests(self):
        state=dict(mode="idle",brightness=2)
        with patch.object(lc,"ready",return_value=state),patch.object(lc,"request",return_value=state), \
             patch.object(lc,"Proxy") as proxy,patch.object(lc,"keyboard",nullcontext), \
             patch.object(lc,"wait_until"),patch("builtins.print"):
            proxy.return_value.api.return_value=lc.DEVICE
            log=[]
            for n in (1,2):
                lc.run(n,log.append)
            for stage,n,changed in [("1A",0,0),("1B",20,0),("1C",20,1),("2A",6,200),("2B",36,34)]:
                rows=[r["changed"] for r in log if r.get("stage")==stage and "changed" in r]
                self.assertEqual(len(rows),n)
                self.assertEqual(max(rows,default=0),changed)
            proxy.return_value.api.return_value="wrong device"
            with self.assertRaises(RuntimeError):
                lc.run(1,log.append)

    def test_direct_updates(self):
        state=dict(mode="idle",brightness=2)
        with patch.object(lc,"ready",return_value=state),patch.object(lc,"request",return_value=state), \
             patch.object(lc,"Proxy") as proxy,patch.object(lc,"keyboard",nullcontext), \
             patch.object(lc,"wait_until"),patch("builtins.print"):
            api=proxy.return_value.api
            api.return_value=lc.DEVICE
            lc.run(3,lambda row:None)
            ops=[call.args[0] for call in api.call_args_list]
            self.assertNotIn("diy_upload",ops)
            self.assertEqual(ops.count("diy_fill"),33)
            self.assertEqual(ops.count("diy_pixel"),16)
            self.assertEqual(ops.count("color"),17)
            for b in (1,2):
                for i in (0,1):
                    frame=lc.pixels("3D",i,b)
                    lc.transmit(proxy.return_value,"3D",frame,b)
                    raw=bytes.fromhex(api.call_args.kwargs["rgb"])
                    actual=bytes(max(2,x*b//100) if x else 0 for x in raw)
                    self.assertEqual(actual.hex(),frame[0][1:])

    def test_gradient(self):
        import gradient_check as gradient
        for b in (1,2):
            colors=gradient.ramp(b)
            n=len(colors)-1
            self.assertEqual(n,255*b//100)
            levels=[0]*lc.LEDS
            for i,rgb in gradient.sweep(b):
                r,g,blue=bytes.fromhex(rgb)
                self.assertEqual((r,g,blue),(levels[i]+1,0,n-levels[i]-1))
                levels[i]=r
                self.assertLessEqual(max(levels)-min(levels),1)
            self.assertEqual(levels,[n]*lc.LEDS)
        with patch.object(lc,"Proxy") as proxy,patch("builtins.print"):
            gradient.run(proxy.return_value,2,lambda:None,lambda *args:None,lambda row:None)
            calls=proxy.return_value.api.call_args_list
            ops=[c.args[0] for c in calls]
            self.assertEqual(ops.count("diy_fill"),10)
            self.assertEqual(ops.count("diy_pixel"),1000)
            self.assertNotIn("diy_upload",ops)
            self.assertEqual(ops[-3:],["diy","scene_effect","color"])
            for rgb in calls[-2].kwargs["colors"]:
                self.assertEqual(sum(v*2//100 for v in bytes.fromhex(rgb)),5)

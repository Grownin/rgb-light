//! Offline protocol witness for geometry changes. Fake radio captures actual
//! Controller::diy_upload encoding; no BLE feature, no runtime app.
use std::{collections::BTreeMap, sync::{Arc,Mutex}, time::Duration};
use glowmote_control::{Controller,Radio,Link,LightInfo};
use glowmote_core::{Rgb,ideal::{self,DiyUpload,DiyMode}};

type Log=Arc<Mutex<Vec<DiyUpload>>>;
struct RecordingRadio(Log);
struct RecordingLink(Log);
impl Radio for RecordingRadio {
    type Found=String;type Link=RecordingLink;
    fn name(f:&String)->&str {f}
    async fn scan(&self,_:Duration)->anyhow::Result<Vec<String>> {Ok(vec!["SYNTHETIC-NO-RADIO".into()])}
    async fn connect(&self,_:String)->anyhow::Result<Self::Link> {Ok(RecordingLink(self.0.clone()))}
}
impl Link for RecordingLink {
    fn name(&self)->&str {"SYNTHETIC-NO-RADIO"}
    async fn send(&mut self,_:&ideal::Packet)->anyhow::Result<Option<String>> {panic!("unexpected control")}
    async fn send_unacked(&mut self,_:&ideal::Packet)->anyhow::Result<()> {panic!("unexpected control")}
    async fn send_scene(&mut self,_:&ideal::Packet,_:&[u8])->anyhow::Result<bool> {panic!("unexpected scene")}
    async fn send_diy_upload(&mut self,u:&DiyUpload)->anyhow::Result<bool> {
        self.0.lock().unwrap().push(u.clone());Ok(true)
    }
    async fn send_rhythm(&mut self,_:&ideal::Packet)->anyhow::Result<()> {panic!("unexpected rhythm")}
    async fn disconnect(self)->anyhow::Result<()> {Ok(())}
    async fn info(&mut self)->anyhow::Result<LightInfo> {panic!("unexpected info")}
}

const COLORS:[Rgb;4]=[Rgb::new(0,1,2),Rgb::new(0,2,1),Rgb::new(1,0,2),Rgb::new(2,0,1)];
fn pixelize(widths:&[u16],colors:&[Rgb])->Vec<Rgb> {
    widths.iter().zip(colors).flat_map(|(&n,&c)|std::iter::repeat_n(c,n as usize)).collect()
}
fn histogram(p:&[Rgb])->BTreeMap<String,usize> {
    let mut h=BTreeMap::new();
    for c in p {*h.entry(c.to_string()).or_insert(0)+=1;}
    h
}
fn budget(c:Rgb)->(u16,u8,bool) {
    (c.r as u16+c.g as u16+c.b as u16,c.r.max(c.g).max(c.b),c==Rgb::new(0,0,0))
}
fn pair(k:usize,n:usize,black_ends:bool)->(Vec<Rgb>,Vec<Rgb>) {
    assert!(k>=2&&k<=4&&n>k);
    let available=if black_ends {180} else {200};
    assert!(n<available);
    let mut color:Vec<_>=(0..n).map(|i|COLORS[i%k]).collect();
    let mut a=vec![1u16;n];
    // Known first run has surplus width; transfer only to same-colour
    // separated occurrence at index k. Never create adjacent equal runs
    // or zero-width spans, always preserve global color counts.
    for i in 0..available-n {a[i%n]+=1;}
    let mut b=a.clone();
    let moved=(a[0]-1).min(7);
    assert!(moved>0);
    b[0]-=moved;b[k]+=moved;
    if black_ends {
        color.insert(0,Rgb::new(0,0,0));color.push(Rgb::new(0,0,0));
        a.insert(0,12);b.insert(0,12);a.push(8);b.push(8);
    }
    (pixelize(&a,&color),pixelize(&b,&color))
}
fn assert_encoding(a:&DiyUpload,b:&DiyUpload,p:&[Rgb],q:&[Rgb]) {
    assert_ne!(p,q);
    assert_eq!(p.len(),200);assert_eq!(q.len(),200);
    assert_eq!(histogram(p),histogram(q));
    assert!(p.iter().zip(q).all(|(&a,&b)|budget(a)==budget(b)));
    let r=ideal::diy_runs(p,DiyMode::Static,100);let s=ideal::diy_runs(q,DiyMode::Static,100);
    assert_eq!(r.len(),s.len());
    assert_eq!(r.iter().map(|r|r.color).collect::<Vec<_>>(),s.iter().map(|r|r.color).collect::<Vec<_>>());
    assert_eq!(r.iter().map(|r|r.count).sum::<u16>(),200);
    assert_eq!(s.iter().map(|r|r.count).sum::<u16>(),200);
    assert_ne!(r.iter().map(|r|r.count).collect::<Vec<_>>(),s.iter().map(|r|r.count).collect::<Vec<_>>());
    // Compare actual controller output against pure encoder, not a parallel
    // reimplementation of the record bytes.
    assert_eq!(a,&ideal::diy_upload(&r,200).unwrap());
    assert_eq!(b,&ideal::diy_upload(&s,200).unwrap());
    assert_eq!(a.header,b.header);assert_eq!(ideal::encrypt(&a.header),ideal::encrypt(&b.header));
    assert_eq!(a.frames.len(),r.len().div_ceil(14));
    assert_eq!(a.frames.len(),b.frames.len());assert_ne!(a.frames,b.frames);
    for (i,(x,y)) in a.frames.iter().zip(&b.frames).enumerate() {
        assert_eq!(x.len(),100);assert_eq!(y.len(),100);
        assert_eq!(x[0],y[0]);assert_eq!(x[1] as usize,i);assert_eq!(y[1] as usize,i);
        let k=(r.len()-i*14).min(14);assert_eq!(x[0] as usize,k*7+1);
        for j in 0..k {
            let off=2+j*7;
            assert_eq!(u16::from_be_bytes([x[off],x[off+1]]),r[i*14+j].count);
            assert_eq!(u16::from_be_bytes([y[off],y[off+1]]),s[i*14+j].count);
            // 200 LEDs, all widths positive within u8 low byte; high byte 0.
            assert_eq!(x[off],0);assert_eq!(y[off],0);
            assert_eq!(&x[off+2..off+7],&y[off+2..off+7]);assert_eq!(&x[off+5..off+7],&[2,100]);
        }
        assert!(x[2+7*k..].iter().all(|v|*v==0));
        assert!(y[2+7*k..].iter().all(|v|*v==0));
    }
    // Successful standard send_diy_upload source sequence:
    // 4 AES control writes (unacked reset, acked header, acked close,
    // unacked finish) plus N raw bulk frames, N indexed + 2 control ACKs.
    // This equation is a protocol-workload witness, NOT a measurement
    // of actual RF retransmission or firmware render latency.
    let n=a.frames.len();
    let lengths=(4+n,64+100*n,n+2);
    println!("runs={} frames={n}, writes={}, app_bytes={}, expected_acks={}",r.len(),lengths.0,lengths.1,lengths.2);
    assert_eq!(ideal::encrypt(&ideal::diy_upload_done()).len(),16);
    assert_eq!(ideal::encrypt(&ideal::diy_upload_finish(true)).len(),16);
}

#[tokio::test]
async fn same_width_workload_for_2_to_4_colors_and_chunk_edges() {
    let log:Log=Default::default();
    let c=Controller::with_radio(RecordingRadio(log.clone()),Duration::ZERO);
    c.connect_matching(None).await.unwrap();
    for (colors,runs,black) in [(2,3,false),(2,14,false),(2,15,false),(3,6,false),(3,28,false),(3,29,false),
                                (4,8,false),(4,14,false),(4,15,false),(4,57,false),(4,198,false),(3,12,true),(2,13,true)] {
        let (p,q)=pair(colors,runs,black);
        let strings=|p:&[Rgb]|p.iter().map(|v|v.to_string()).collect::<Vec<_>>();
        // Test actual ordinary upload parser + adjacent coalescing + static
        // mode, not the deferred/audition or diy_animate API.
        let ((),ra)=c.diy_upload_with_receipt(&strings(&p)).await.unwrap();
        let ((),rb)=c.diy_upload_with_receipt(&strings(&q)).await.unwrap();
        assert!(ra.is_none()&&rb.is_none(),"fake radio must not forge transport receipt");
        let mut rows=log.lock().unwrap();assert_eq!(rows.len(),2);
        assert_encoding(&rows[0],&rows[1],&p,&q);rows.clear();
    }
}
#[test]
fn reject_merge_zero_or_off_strip_geometry_and_two_unique_runs_fixed() {
    // 2 runs of 2 unique colors with fixed histogram have fixed width
    // in that order; width redistribution requires repeated colour runs.
    let p=pixelize(&[130,70],&COLORS[..2]);
    let q=pixelize(&[120,80],&COLORS[..2]);
    assert_ne!(histogram(&p),histogram(&q));
    let a=pixelize(&[70,60,70],&[COLORS[0],COLORS[1],COLORS[0]]);
    let merged=pixelize(&[140,60,0],&[COLORS[0],COLORS[1],COLORS[0]]);
    assert_eq!(histogram(&a),histogram(&merged));
    assert_ne!(ideal::diy_runs(&a,DiyMode::Static,100).len(),ideal::diy_runs(&merged,DiyMode::Static,100).len());
    let bad=ideal::DiyRun{count:0,color:COLORS[0],mode:DiyMode::Static,speed:100};
    assert!(ideal::diy_upload(&[bad],200).is_err());
    let bad=ideal::DiyRun{count:201,..bad};
    assert!(ideal::diy_upload(&[bad],200).is_err());
    assert!(ideal::diy_upload(&[ideal::DiyRun{count:101,..bad},ideal::DiyRun{count:100,..bad}],200).is_err());
    // Protocol permits partial strip, unlike strict geometry eligibility.
    assert!(ideal::diy_upload(&[ideal::DiyRun{count:199,..bad}],200).is_ok());
}

//! Sealed, explicitly low-level static drawing for a manual/timed staging trial.
use crate::{Rgb, ideal};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct StaticDrawing {
    upload: ideal::DiyUpload,
    count: u8,
    brightness: u8,
}
impl StaticDrawing {
    pub fn new(brightness: u8, segments: &[(u16, u8)]) -> Result<Self, &'static str> {
        if !matches!(brightness, 2 | 3) || !matches!(segments.len(), 2..=14) {
            return Err("only 2/3 percent and 2–14 static runs");
        }
        let mut total = 0u16;
        let mut counts = [0u16; 2];
        let mut last = None;
        let mut runs = Vec::with_capacity(segments.len());
        for &(count, color) in segments {
            if !(4..=200).contains(&count) || color > 1 || last == Some(color) {
                return Err("invalid compact segment");
            }
            total = total.checked_add(count).ok_or("LED count overflow")?;
            if total > 200 {
                return Err("LED count");
            }
            counts[usize::from(color)] += count;
            last = Some(color);
            runs.push(ideal::DiyRun {
                count,
                color: if color == 0 {
                    Rgb::new(1, 1, 2)
                } else {
                    Rgb::new(1, 2, 1)
                },
                mode: ideal::DiyMode::Static,
                speed: 100,
            });
        }
        if total != 200 || counts.iter().any(|&n| n < 24) {
            return Err("exactly 200 pixels and at least 24 of each verified ink");
        }
        let upload = ideal::diy_upload(&runs, 200).map_err(|_| "invalid fixed drawing")?;
        Ok(Self {
            upload,
            count: segments.len() as u8,
            brightness,
        })
    }
    pub fn groups(n: u8, first: u8) -> Result<Self, &'static str> {
        if !matches!(n, 2 | 3 | 6 | 12) || first > 1 {
            return Err("unapproved static layout");
        }
        let mut segments = Vec::new();
        for i in 0..u16::from(n) {
            let a = (200 * i) / u16::from(n);
            let b = (200 * (i + 1)) / u16::from(n);
            segments.push((b - a, first ^ ((i % 2) as u8)));
        }
        Self::new(2, &segments)
    }
    pub fn upload(&self) -> &ideal::DiyUpload {
        &self.upload
    }
    pub fn count(&self) -> u8 {
        self.count
    }
    pub fn brightness(&self) -> u8 {
        self.brightness
    }
}

/// Existing ordinary static drawing used only as readback identity, never
/// transmitted by music accent. Budget matches the observed native pair ±1.
pub struct AccentBefore(ideal::DiyUpload);
impl AccentBefore {
    pub fn new(segments:&[(u16,[u8;3])])->Result<Self,&'static str> {
        if !(2..=14).contains(&segments.len()) {return Err("compact prior required");}
        let mut runs=Vec::new();let mut ink=None;let mut counts=[0u16;2];let mut total=0u16;let mut last=None;
        for &(n,c) in segments {
            let sum:u16=c.iter().map(|&x|u16::from(x)).sum();
            let peak=*c.iter().max().unwrap();
            if !(4..=200).contains(&n)||!(6..=7).contains(&sum)||!(3..=5).contains(&peak)||c[1]==c[2]||last==Some(c){return Err("prior ink/budget");}
            let a=*ink.get_or_insert(c);
            let index=if c==a {0} else if c==[a[0],a[2],a[1]] {1} else {return Err("prior pair");};
            total=total.checked_add(n).ok_or("prior length")?;
            if total>200{return Err("prior length");} counts[index]+=n;last=Some(c);
            runs.push(ideal::DiyRun{count:n,color:Rgb::new(c[0],c[1],c[2]),mode:ideal::DiyMode::Static,speed:100});
        }
        if total!=200||counts.iter().any(|&x|x<24){return Err("prior length/coverage");}
        Ok(Self(ideal::diy_upload(&runs,200).map_err(|_|"prior invalid")?))
    }
    pub fn upload(&self)->&ideal::DiyUpload {&self.0}
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn music_prior_drawing_sealed() {
        assert!(AccentBefore::new(&[(100,[2,1,3]),(100,[2,3,1])]).is_ok());
        for bad in [vec![(100,[2,1,4]),(100,[3,2,1])],vec![(199,[2,1,3]),(1,[2,3,1])],
            vec![(100,[2,1,4]),(100,[2,4,2])],vec![(100,[1,2,1]),(100,[1,1,2])]]{
            assert!(AccentBefore::new(&bad).is_err());
        }
    }
    #[test]
    fn sealed_static_budget_and_len() {
        assert!(StaticDrawing::new(2, &[(100, 0), (100, 1)]).is_ok());
        assert!(StaticDrawing::groups(12, 0).is_ok());
        for bad in [
            vec![(100, 0), (100, 0)],
            vec![(100, 1), (101, 0)],
            vec![(190, 0), (10, 1)],
            vec![(100, 0), (100, 2)],
            vec![(100, 0), (99, 1)],
        ] {
            assert!(StaticDrawing::new(2, &bad).is_err());
        }
        assert!(StaticDrawing::new(1, &[(100, 0), (100, 1)]).is_err());
    }
}
